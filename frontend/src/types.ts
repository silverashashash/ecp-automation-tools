export interface LoadedModuleInfo {
  name: string;
  file: string;
  prefix: string;
  description: string;
}

export interface SystemInfo {
  mode: string;
  device_name: string;
  os: string;
  python: string;
  data_root: string;
  bundle_dir: string;
  bundle_version: string;
  bundle_updated_at: string;
  capabilities: string[];
  loaded_modules: LoadedModuleInfo[];
}

export interface SessionItem {
  key: string;
  site: "ecp" | "etp";
  environment: "external" | "internal";
  label: string;
  host: string;
  note: string;
  supported: boolean;
  state: "ready" | "needs_login" | "browser_stopped" | "unsupported" | "error";
  message: string;
}

export interface ToolSiteProps {
  site: SessionItem["site"];
  environment: SessionItem["environment"];
  onSiteChange: (site: SessionItem["site"], environment: SessionItem["environment"]) => void;
}

export interface ToolItem {
  id: string;
  code: string;
  name: string;
  stage?: number;
  category: "online" | "offline";
  sites: string[];
  mode: "native" | "legacy_bridge" | "planned";
  route: string;
  status: "ready" | "beta" | "planned";
  summary: string;
}

export interface ProjectItem {
  project_id: string;
  project_code: string;
  project_name: string;
  procurement_type: string;
}

export interface LockedProject extends ProjectItem {
  site: "ecp" | "etp";
  environment: "external" | "internal";
  site_label: string;
}

export interface TaskRow {
  task_id: string;
  tool_code: string;
  site: string;
  status: string;
  progress: number;
  error_message: string;
  updated_at: string;
}

export interface SubbidArtifact {
  artifact_id: string;
  filename: string;
  download_url: string;
}

export interface SubbidTaskDetail {
  task_id: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled" | "needs_login";
  progress: number;
  error_code: string;
  error_message: string;
  payload: {
    environment?: string;
    procurement_type?: string;
    project_code?: string;
  };
  progress_message: string;
  progress_log: Array<{ at?: string; progress?: number; message?: string }>;
  result: {
    stage?: string;
    project_name?: string;
    subbid_count?: number;
    material_count?: number;
    skipped_missing_request_code?: number;
    ambiguous_request_codes?: string[];
    filename?: string;
  };
  artifacts: SubbidArtifact[];
  updated_at: string;
}
