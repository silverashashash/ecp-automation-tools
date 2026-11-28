import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "app_bundle"), *sys.path]):
    from modules import subbid_api
    from shared.demand_list_tools import load_demand_workbook


class EcpDemandWorkbookTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.path = self.directory / "需求.xlsx"

    def write_source(self, headers, values):
        wb = Workbook()
        wb.active.append(headers)
        wb.active.append(values)
        wb.save(self.path)
        wb.close()

    def test_ecp_uses_windows_alias_priority_even_when_preferred_column_is_later(self):
        pairs = [
            ("分标名称", "物资"), ("分标编号", "S1"),
            ("采购申请唯一标识", "唯一"), ("采购申请号", "号码"), ("采购申请标识", "123456789000010"),
            ("分包名称", "包9"), ("包号", "包1"),
            ("技术规范书ID编码", "最低"), ("技术规范书编号", "编号"), ("技术规范书编码", "编码"),
            ("技术规范书ID号", "次选"), ("技术规范书id", "小写"), ("技术规范书Id", "混合"), ("技术规范书ID", "首选"),
        ]
        for columns in (pairs, list(reversed(pairs))):
            with self.subTest(order=[name for name, _ in columns]):
                headers, values = zip(*columns)
                self.write_source(headers, values)
                row = load_demand_workbook(str(self.path), site="ecp")[0][0]
                self.assertEqual((row["req_code"], row["pkg_name"], row["spec_id"]), ("1234567890", "包1", "首选"))
                self.assertEqual(row["raw_req_code"], "123456789000010")
        self.write_source(*zip(*pairs))
        etp = load_demand_workbook(str(self.path), site="etp")[0][0]
        self.assertEqual((etp["req_code"], etp["pkg_name"], etp["spec_id"]), ("号码", "包9", "最低"))

    def run_job(self, code, browser, client, **options):
        source = subbid_api._register_file(self.path, self.path.name, "demand")
        fields = dict(site="ecp", action="generate", project_code=code, demand_file_id=source["file_id"])
        fields.update(options)
        settings = SimpleNamespace(report_root=self.directory)
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(container=SimpleNamespace(settings=settings))))
        with (
            patch.object(subbid_api, "_get_site_session", return_value=browser) as session,
            patch.object(subbid_api, "DesktopApiClient", return_value=client),
            patch.object(subbid_api.threading, "Thread", side_effect=lambda *, target, **_: SimpleNamespace(start=target)),
        ):
            start = subbid_api.run_subbid_job(subbid_api.SubbidRunRequest(**fields), request)
        return subbid_api.get_subbid_job(start["job_id"]), session

    def test_demand_conversion_survives_online_failures_and_exports_no_validation_report(self):
        self.write_source(["分标名称", "分标编号", "采购申请号", "包号"], ["物资", "S1", "123456789000010", "包1"])
        for failure, expected_status in (
            ("no_code", "failed"), ("not_logged_in", "needs_login"), ("project_not_found", "failed"),
            ("no_subbids", "failed"), ("incomplete_page", "failed"),
        ):
            with self.subTest(failure=failure), patch.dict(subbid_api._FILES), patch.dict(subbid_api._JOBS):
                browser = Mock()
                browser.status.return_value = SimpleNamespace(
                    state=SimpleNamespace(value="needs_login" if failure == "not_logged_in" else "ready"),
                    message="请登录 ECP",
                )
                client = Mock(spec=["getPurprjMaitByCondition", "selectByPurchase", "selectPurreqByPurchase", "site"])
                client.site = "ecp"
                projects = [] if failure == "project_not_found" else [{"purprjCode": "P", "purprjId": 1}]
                client.getPurprjMaitByCondition.return_value = projects, len(projects)
                client.selectByPurchase.return_value = [] if failure == "no_subbids" else [{"subbidId": 12}]
                client.selectPurreqByPurchase.side_effect = [([{"purreqId": 1}], 2), ([], 2)]
                job, session = self.run_job("" if failure == "no_code" else "P", browser, client)
                self.assertEqual(job["status"], expected_status)
                self.assertIn("在线核对", job["error"])
                self.assertIsNone(job["validation_file"])
                self.assertEqual(job["summary"]["material_rows"], 1)
                file = subbid_api.download_subbid_file(job["material_file"]["file_id"])
                wb = load_workbook(file.path, read_only=True)
                try:
                    self.assertEqual(list(wb.active.values)[1], ("物资", "S1", "1234567890", "包1"))
                finally:
                    wb.close()
                if failure == "no_code":
                    session.assert_not_called()
                if failure in {"no_code", "not_logged_in"}:
                    client.getPurprjMaitByCondition.assert_not_called()

    def test_successful_online_check_publishes_report_for_prepared_workbook(self):
        self.write_source(["分标名称", "分标编号", "采购申请标识", "包号", "技术规范书ID"], ["物资", "S1", "1234567890", "包1", "T"])
        browser = Mock()
        browser.status.return_value.state.value = "ready"
        client = Mock(spec=["getPurprjMaitByCondition", "selectByPurchase", "selectPurreqByPurchase", "site"])
        client.getPurprjMaitByCondition.return_value = [{"purprjCode": "P", "purprjId": 1}], 1
        client.selectByPurchase.return_value = [{"subbidId": 12, "subbidName": "物资", "subbidCode": "S1"}]
        client.selectPurreqByPurchase.return_value = [{"subbidId": 12, "provReqUniqueCode": "123456789000010", "techSpecId": "T"}], 1
        with patch.dict(subbid_api._FILES), patch.dict(subbid_api._JOBS):
            job, _ = self.run_job("P", browser, client)
            self.assertEqual(job["status"], "succeeded")
            self.assertEqual(job["summary"]["validation_counts"], {"一致": 1})
            self.assertIsNotNone(job["material_file"])
            self.assertIsNotNone(job["validation_file"])
            with self.assertRaises(HTTPException):
                self.run_job("", browser, client, action="assign", dry_run=False)
            with self.assertRaises(HTTPException):
                self.run_job("", browser, client, site="etp")
