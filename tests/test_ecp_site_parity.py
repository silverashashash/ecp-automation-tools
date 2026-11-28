import asyncio
import io
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import UploadFile

from apps.desktop_agent.template_relation_tasks import EtpTemplateRelationTaskHandlers
from ecp_tools.integrations.etp.template_admin import EtpTemplateAdminClient
from ecp_tools.integrations.etp.template_relation import EtpTemplateRelationClient

# The local hub adds its selected business bundle to the module search path.
with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "app_bundle"), *sys.path]):
    from modules import subbid_api, template_create_api
    from shared.desktop_api import DesktopApiClient, SITE_HOSTS


class SiteParityTests(unittest.TestCase):
    def test_cross_site_session_is_rejected_before_any_request(self):
        for selected, other in [("ecp", "etp"), ("etp", "ecp")]:
            wrong_host = SITE_HOSTS[other, "external"]
            session = SimpleNamespace(host=wrong_host, profile=SimpleNamespace(host=wrong_host))
            with self.subTest(site=selected), patch("requests.Session.post") as post:
                with self.assertRaises(ValueError):
                    DesktopApiClient(session, site=selected)
                with self.assertRaises(ValueError):
                    EtpTemplateAdminClient(session, "external", site=selected)
                with self.assertRaises(ValueError):
                    EtpTemplateRelationClient(session, "external", "tender", site=selected)
                post.assert_not_called()

    def test_package_configuration_only_exposes_and_accepts_fields_for_its_site(self):
        ecp = subbid_api.get_config_options("ecp")
        etp = subbid_api.get_config_options()
        self.assertEqual(ecp["default_config"], {
            "priceMode": 130050002, "purreqAttachUploadReq": 130062004, "bidEvaluationStatus": 130218001,
        })
        self.assertEqual(etp["default_config"]["bidEvaluationStatus"], 220163001)
        self.assertIn("visPurprjFlagPkg", etp["default_config"])
        self.assertIn("allowForeignBidFlag", etp["default_config"])
        selected = {**ecp["default_config"], "priceMode": 130050005}
        self.assertEqual(subbid_api._package_config("ecp", selected), selected)
        with self.assertRaises(ValueError):
            subbid_api._package_config("ecp", etp["default_config"])

    def test_procurement_request_preserves_site_specific_non_tender_context(self):
        for (site, environment), host in SITE_HOSTS.items():
            with self.subTest(site=site, environment=environment):
                session = Mock()
                session.profile.host = host
                session.token.return_value = "test"
                session.cookie_header.return_value = "test=local"
                session.encrypt.side_effect = lambda value: value
                client = DesktopApiClient(session, site=site, environment=environment, pfi=3)
                response = Mock(text='{"resultValue":{"items":[],"itemCount":0}}')
                with patch("requests.Session.post", return_value=response) as post:
                    client.getPurprjMaitByCondition("demo")
                base = host + ("/ecp2.0" if site == "ecp" else "")
                self.assertEqual(post.call_args.args[0], base + "/ecppurmgmt/v1/api/prjsetup/distribute/getPurprjMaitByCondition")
                headers = post.call_args.kwargs["headers"]
                self.assertEqual(headers["Referer"], base + "/evaluate/")
                self.assertEqual(headers["pageFromIndex"], "3@bidding")
                body = json.loads(post.call_args.kwargs["data"].removeprefix("test"))
                self.assertEqual(body["pageFromIndex"], "1@bidding" if site == "ecp" else "3@bidding")

    def test_package_readback_requires_each_expected_package_and_its_configuration(self):
        config = subbid_api.get_config_options("ecp")["default_config"]
        expected = [{"bidpkgId": 1, "bidpkgName": "包1"}, {"bidpkgId": 2, "bidpkgName": "包2"}]
        first, second = [{**item, **config} for item in expected]
        for readings, counts in [
            ([second, first], (2, 0)),
            ([], (0, 2)),
            ([second], (1, 1)),
            ([first, second, second], (1, 1)),
            ([first, {**second, "bidEvaluationStatus": 220163001}], (1, 1)),
        ]:
            with self.subTest(readings=readings):
                result = subbid_api._verify_ecp_package_config(expected, readings, config, "分标", Mock())
                self.assertEqual(result, counts)

    def test_template_form_passes_the_right_organization_to_the_creation_plan(self):
        for site, override, expected in [
            ("ecp", "", template_create_api.ECP_ORGANIZATION_IDS),
            ("etp", "", template_create_api.ORGANIZATION_IDS),
            ("ecp", "101，102", (101, 102)),
        ]:
            with self.subTest(site=site, override=override):
                container = Mock()
                container.settings.max_upload_bytes = 100
                container.runner.submit.side_effect = lambda task_id, prepare: prepare()
                request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(container=container)))
                asyncio.run(template_create_api.prepare_template(
                    request=request, environment="external", template_name="示例", template_type="技术详评模板",
                    material_category="其他", version="1", lowest_score="0", highest_score="100",
                    workbook_file=UploadFile(io.BytesIO(), filename="example.xlsx"),
                    site=site, organization_id=override,
                ))
                metadata = container.template_create.prepare.call_args.args[1]
                self.assertEqual(metadata.organization_ids, expected)
                self.assertEqual(container.repository.create_task.call_args.kwargs["site"], site)

    def test_relation_preflight_resolves_the_actual_template_for_each_procurement_type(self):
        handlers = EtpTemplateRelationTaskHandlers(Mock(), Mock())
        client = Mock()
        client.locate_and_activate.return_value = SimpleNamespace(project_id="1", project_name="示例")
        client.list_packages.return_value = [{"SUBBIDNAME": "标", "BIDPKGNAME": "包", "BIDPKGID": "1"}]
        client.list_weight_types.return_value = [{"wtName": "技术", "purprjScoreWtTypeId": 2}]
        client.list_standard_templates.return_value = [
            {"tmplName": "同名", "ver": version, "evabidTmplId": version, "useFlag": "130121002"}
            for version in (2, 1)
        ]
        for site, procurement, cell, expected in [
            ("ecp", "non_tender", "同名", "1"), ("ecp", "tender", "同名", "2"),
            ("ecp", "non_tender", "同名|2", "2"), ("etp", "non_tender", "同名", "2"),
        ]:
            with self.subTest(site=site, procurement=procurement, cell=cell):
                client.site = site
                client.procurement_type = procurement
                row = {"subbid_name": "标", "package_name": "包", "row_number": 2, "technical_detailed": cell}
                with patch.object(handlers, "_client", return_value=client):
                    result = handlers.preflight({"site": site, "project_code": "demo", "rows": [row]})
                self.assertEqual(result["errors"], [])
                self.assertEqual(result["preview"][0]["version"], expected)
