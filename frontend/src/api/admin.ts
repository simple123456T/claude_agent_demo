import { apiFetch, jsonBody } from "./client";
import type { DatasetDefinition } from "./semantic";

export type EngineName = "postgres" | "mysql" | "clickhouse";

export interface DataSource {
  id: string;
  name: string;
  engine: EngineName;
  host: string;
  port: number;
  database: string;
  username: string;
  schemas: string[];
  last_tested_at: string | null;
  last_test_ok: boolean | null;
  last_test_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface DataSourceInput {
  name: string;
  engine: EngineName;
  host: string;
  port: number;
  database: string;
  username: string;
  password?: string;
  schemas: string[];
}

export interface SourceOption {
  id: string;
  name: string;
  engine: EngineName;
  schemas: string[];
}

export interface TableColumn {
  name: string;
  type: string;
  nullable: boolean;
}

export interface TableInfo {
  schema_name: string;
  table: string;
  columns: TableColumn[];
}

export interface SourceCatalog {
  tables: TableInfo[];
  truncated: boolean;
}

export interface SemanticDatasetRecord {
  id: string;
  data_source_id: string;
  status: "draft" | "published" | "archived";
  version: number;
  definition: DatasetDefinition;
  created_at: string;
  updated_at: string;
}

export interface SemanticDatasetInput {
  data_source_id: string;
  definition: DatasetDefinition;
  status: "draft" | "published";
}

const base = (workspaceId: string) => `/workspaces/${workspaceId}`;

export const listDataSources = (workspaceId: string) =>
  apiFetch<DataSource[]>(`${base(workspaceId)}/data-sources`);

export const createDataSource = (workspaceId: string, body: DataSourceInput) =>
  apiFetch<DataSource>(`${base(workspaceId)}/data-sources`, jsonBody(body));

export const updateDataSource = (workspaceId: string, sourceId: string, body: Partial<DataSourceInput>) =>
  apiFetch<DataSource>(`${base(workspaceId)}/data-sources/${sourceId}`, {
    method: "PUT",
    body: JSON.stringify(body),
  });

export const testDataSource = (workspaceId: string, sourceId: string) =>
  apiFetch<{ ok: boolean; latency_ms: number; error: string | null }>(
    `${base(workspaceId)}/data-sources/${sourceId}/test`,
    { method: "POST" },
  );

export const deleteDataSource = (workspaceId: string, sourceId: string) =>
  apiFetch<void>(`${base(workspaceId)}/data-sources/${sourceId}`, { method: "DELETE" });

export const readSourceCatalog = (workspaceId: string, sourceId: string) =>
  apiFetch<SourceCatalog>(`${base(workspaceId)}/data-sources/${sourceId}/catalog`);

export const listSourceOptions = (workspaceId: string) =>
  apiFetch<SourceOption[]>(`${base(workspaceId)}/semantic-datasets/sources`);

export const listSemanticDatasets = (workspaceId: string) =>
  apiFetch<SemanticDatasetRecord[]>(`${base(workspaceId)}/semantic-datasets`);

export const createSemanticDataset = (workspaceId: string, body: SemanticDatasetInput) =>
  apiFetch<SemanticDatasetRecord>(`${base(workspaceId)}/semantic-datasets`, jsonBody(body));

export const updateSemanticDataset = (
  workspaceId: string,
  datasetId: string,
  body: SemanticDatasetInput,
) =>
  apiFetch<SemanticDatasetRecord>(`${base(workspaceId)}/semantic-datasets/${datasetId}`, {
    method: "PUT",
    body: JSON.stringify(body),
  });

export const deleteSemanticDataset = (workspaceId: string, datasetId: string) =>
  apiFetch<void>(`${base(workspaceId)}/semantic-datasets/${datasetId}`, { method: "DELETE" });

