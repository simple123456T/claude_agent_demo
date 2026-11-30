export interface MetricDefinition {
  name: string;
  aggregation: "sum" | "count" | "count_distinct" | "avg" | "min" | "max";
  column?: string | null;
  label?: string | null;
  description?: string | null;
  unit?: string | null;
}

export interface DatasetDefinition {
  name: string;
  version: string;
  table: string;
  schema_name: string | null;
  label?: string | null;
  description?: string | null;
  columns: Record<string, { name: string }>;
  dimensions: Record<string, string>;
  dimension_labels: Record<string, string>;
  time_dimensions: string[];
  metrics: Record<string, MetricDefinition>;
  synonyms: Record<string, string[]>;
}
