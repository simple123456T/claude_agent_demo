import { useCallback, useEffect, useMemo, useState } from "react";
import { DeleteOutlined, EditOutlined, PlusOutlined } from "@ant-design/icons";
import {
  Alert,
  Button,
  Checkbox,
  Drawer,
  Input,
  Popconfirm,
  Radio,
  Select,
  Space,
  Table,
  Tag,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { ApiError } from "../api/client";
import {
  createSemanticDataset,
  deleteSemanticDataset,
  listSemanticDatasets,
  listSourceOptions,
  readSourceCatalog,
  updateSemanticDataset,
} from "../api/admin";
import type {
  SemanticDatasetInput,
  SemanticDatasetRecord,
  SourceCatalog,
  SourceOption,
  TableInfo,
} from "../api/admin";
import type { DatasetDefinition } from "../api/semantic";

const IDENTIFIER = /^[A-Za-z][A-Za-z0-9_]{0,62}$/;
const AGGREGATIONS = [
  { value: "sum", label: "求和" },
  { value: "count", label: "计数（全部行）" },
  { value: "count_distinct", label: "去重计数" },
  { value: "avg", label: "平均值" },
  { value: "min", label: "最小值" },
  { value: "max", label: "最大值" },
] as const;

interface DimensionRow {
  name: string;
  column: string;
  label: string;
  isTime: boolean;
  synonyms: string;
}

interface MetricRow {
  key: number;
  name: string;
  label: string;
  aggregation: "sum" | "count" | "count_distinct" | "avg" | "min" | "max";
  column: string | null;
  unit: string;
  description: string;
  synonyms: string;
}

export function SemanticDatasetsPanel({ workspaceId }: { workspaceId: string }) {
  const [datasets, setDatasets] = useState<SemanticDatasetRecord[]>([]);
  const [sources, setSources] = useState<SourceOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<SemanticDatasetRecord | null>(null);
  const [editorOpen, setEditorOpen] = useState(false);
  const [messageApi, holder] = message.useMessage();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [rows, options] = await Promise.all([
        listSemanticDatasets(workspaceId),
        listSourceOptions(workspaceId),
      ]);
      setDatasets(rows);
      setSources(options);
      setError(null);
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : "读取语义数据集失败");
    } finally {
      setLoading(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    void load();
  }, [load]);

  const columns: ColumnsType<SemanticDatasetRecord> = [
    {
      title: "数据集",
      key: "name",
      render: (_, row) => (
        <Space direction="vertical" size={2}>
          <strong>{row.definition.label ?? row.definition.name}</strong>
          <code>{row.definition.name}</code>
        </Space>
      ),
    },
    {
      title: "物理表",
      key: "table",
      render: (_, row) => `${row.definition.schema_name}.${row.definition.table}`,
    },
    {
      title: "状态",
      dataIndex: "status",
      render: (status: string) => (
        <Tag color={status === "published" ? "green" : status === "draft" ? "gold" : "default"}>
          {status === "published" ? "已发布" : status === "draft" ? "草稿" : "已归档"}
        </Tag>
      ),
    },
    { title: "版本", dataIndex: "version", width: 70 },
    {
      title: "规模",
      key: "size",
      render: (_, row) => `${Object.keys(row.definition.metrics).length} 指标 / ${Object.keys(row.definition.dimensions).length} 维度`,
    },
    {
      title: "操作",
      key: "actions",
      render: (_, row) => (
        <Space>
          <Button size="small" icon={<EditOutlined />} onClick={() => { setEditing(row); setEditorOpen(true); }}>编辑</Button>
          <Popconfirm
            title="删除这个数据集？"
            description="问数页会立即不再显示它；该操作会写入审计。"
            okText="删除"
            okButtonProps={{ danger: true }}
            cancelText="取消"
            onConfirm={async () => {
              try {
                await deleteSemanticDataset(workspaceId, row.id);
                messageApi.success("数据集已删除");
                await load();
              } catch (failure) {
                messageApi.error(failure instanceof ApiError ? failure.message : "删除失败");
              }
            }}
          >
            <Button type="text" danger size="small" icon={<DeleteOutlined />} aria-label={`删除 ${row.definition.name}`} />
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <div>
      {holder}
      <div className="panel-toolbar">
        <div>
          <strong>语义数据集</strong>
          <p>给真实表定义业务名称、指标和维度；发布后才会出现在问数页。</p>
        </div>
        <Button type="primary" icon={<PlusOutlined />} disabled={sources.length === 0} onClick={() => { setEditing(null); setEditorOpen(true); }}>
          新建数据集
        </Button>
      </div>
      {sources.length === 0 && !loading && <Alert type="info" showIcon message="请先由工作区管理员添加数据源。" />}
      {error && <Alert type="error" showIcon message={error} />}
      <Table rowKey="id" loading={loading} columns={columns} dataSource={datasets} pagination={false} scroll={{ x: 850 }} />
      {editorOpen && (
        <DatasetEditor
          workspaceId={workspaceId}
          sources={sources}
          record={editing}
          onClose={() => setEditorOpen(false)}
          onSaved={async () => { setEditorOpen(false); await load(); }}
        />
      )}
    </div>
  );
}

interface EditorProps {
  workspaceId: string;
  sources: SourceOption[];
  record: SemanticDatasetRecord | null;
  onClose: () => void;
  onSaved: () => Promise<void>;
}

function DatasetEditor({ workspaceId, sources, record, onClose, onSaved }: EditorProps) {
  const initial = record?.definition;
  const [name, setName] = useState(initial?.name ?? "");
  const [label, setLabel] = useState(initial?.label ?? "");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [sourceId, setSourceId] = useState<string>(record?.data_source_id ?? sources[0]?.id ?? "");
  const [status, setStatus] = useState<"draft" | "published">(
    record?.status === "draft" ? "draft" : "published",
  );
  const [catalog, setCatalog] = useState<SourceCatalog | null>(null);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [tableKey, setTableKey] = useState("");
  const [dimensions, setDimensions] = useState<DimensionRow[]>([]);
  const [metrics, setMetrics] = useState<MetricRow[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [messageApi, holder] = message.useMessage();

  const hydrate = useCallback((definition: DatasetDefinition, tables: TableInfo[]) => {
    const key = `${definition.schema_name}.${definition.table}`;
    setTableKey(key);
    setDimensions(
      Object.entries(definition.dimensions).map(([dimensionName, column]) => ({
        name: dimensionName,
        column,
        label: definition.dimension_labels[dimensionName] ?? dimensionName,
        isTime: definition.time_dimensions.includes(dimensionName),
        synonyms: (definition.synonyms[dimensionName] ?? []).join("，"),
      })),
    );
    setMetrics(
      Object.values(definition.metrics).map((metric, index) => ({
        key: index + 1,
        name: metric.name,
        label: metric.label ?? metric.name,
        aggregation: metric.aggregation,
        column: metric.column ?? null,
        unit: metric.unit ?? "",
        description: metric.description ?? "",
        synonyms: (definition.synonyms[metric.name] ?? []).join("，"),
      })),
    );
    if (!tables.some((table) => `${table.schema_name}.${table.table}` === key)) {
      setError("当前数据源已没有这张表，或它不在允许的 Schema 中");
    }
  }, []);

  useEffect(() => {
    if (!sourceId) return;
    let cancelled = false;
    setCatalogLoading(true);
    setError(null);
    readSourceCatalog(workspaceId, sourceId)
      .then((result) => {
        if (cancelled) return;
        setCatalog(result);
        if (initial && sourceId === record?.data_source_id) {
          hydrate(initial, result.tables);
        } else {
          setTableKey("");
          setDimensions([]);
          setMetrics([
            { key: 1, name: "row_count", label: "记录数", aggregation: "count", column: null, unit: "行", description: "表中的记录行数", synonyms: "行数，记录条数" },
          ]);
        }
      })
      .catch((failure: unknown) => {
        if (!cancelled) setError(failure instanceof ApiError ? failure.message : "读取表结构失败");
      })
      .finally(() => !cancelled && setCatalogLoading(false));
    return () => { cancelled = true; };
  }, [sourceId, workspaceId, initial, hydrate]);

  const table = useMemo(
    () => catalog?.tables.find((item) => `${item.schema_name}.${item.table}` === tableKey) ?? null,
    [catalog, tableKey],
  );
  const columns = table?.columns ?? [];

  const changeTable = (key: string) => {
    setTableKey(key);
    setDimensions([]);
    setMetrics([
      { key: 1, name: "row_count", label: "记录数", aggregation: "count", column: null, unit: "行", description: "表中的记录行数", synonyms: "行数，记录条数" },
    ]);
  };

  const changeDimensionColumns = (selected: string[]) => {
    setDimensions((current) =>
      selected.map((column) => {
        const existing = current.find((item) => item.column === column);
        const timeHint = /date|time|month|day/i.test(column);
        return existing ?? { name: column, column, label: column, isTime: timeHint, synonyms: "" };
      }),
    );
  };

  const patchDimension = (column: string, patch: Partial<DimensionRow>) =>
    setDimensions((rows) => rows.map((row) => row.column === column ? { ...row, ...patch } : row));
  const patchMetric = (key: number, patch: Partial<MetricRow>) =>
    setMetrics((rows) => rows.map((row) => row.key === key ? { ...row, ...patch } : row));

  const splitSynonyms = (text: string) => text.split(/[,，]/).map((item) => item.trim()).filter(Boolean);

  const save = async () => {
    setError(null);
    if (!IDENTIFIER.test(name)) return setError("数据集标识须以字母开头，只能包含字母、数字和下划线");
    if (!table || !sourceId) return setError("请选择数据源和物理表");
    if (dimensions.some((row) => !IDENTIFIER.test(row.name))) return setError("维度标识不合法，只能包含字母、数字和下划线");
    if (metrics.some((row) => !IDENTIFIER.test(row.name))) return setError("指标标识不合法");
    if (metrics.some((row) => row.aggregation !== "count" && !row.column)) return setError("除全行计数外，指标必须选择字段");
    if (new Set(dimensions.map((d) => d.name)).size !== dimensions.length) return setError("维度标识不能重复");
    if (new Set(metrics.map((m) => m.name)).size !== metrics.length) return setError("指标标识不能重复");
    if (metrics.length + dimensions.length === 0) return setError("至少配置一个指标或维度");

    const synonyms: Record<string, string[]> = {};
    const dimensionLabels: Record<string, string> = {};
    const dimensionMap: Record<string, string> = {};
    for (const row of dimensions) {
      dimensionMap[row.name] = row.column;
      dimensionLabels[row.name] = row.label || row.name;
      if (splitSynonyms(row.synonyms).length) synonyms[row.name] = splitSynonyms(row.synonyms);
    }
    const metricMap: DatasetDefinition["metrics"] = {};
    for (const row of metrics) {
      metricMap[row.name] = {
        name: row.name,
        label: row.label || row.name,
        aggregation: row.aggregation,
        column: row.aggregation === "count" ? null : row.column,
        unit: row.unit || null,
        description: row.description || null,
      };
      if (splitSynonyms(row.synonyms).length) synonyms[row.name] = splitSynonyms(row.synonyms);
    }
    const definition: DatasetDefinition = {
      name,
      version: record?.definition.version ?? "1",
      schema_name: table.schema_name,
      table: table.table,
      label: label || name,
      description: description || null,
      columns: Object.fromEntries(columns.map((column) => [column.name, { name: column.name }])),
      dimensions: dimensionMap,
      dimension_labels: dimensionLabels,
      time_dimensions: dimensions.filter((row) => row.isTime).map((row) => row.name),
      metrics: metricMap,
      synonyms,
    };
    const body: SemanticDatasetInput = { data_source_id: sourceId, definition, status };
    setSaving(true);
    try {
      if (record) await updateSemanticDataset(workspaceId, record.id, body);
      else await createSemanticDataset(workspaceId, body);
      messageApi.success(record ? `已保存为版本 ${record.version + 1}` : "数据集已创建并校验通过");
      await onSaved();
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Drawer
      title={record ? `编辑数据集 · v${record.version}` : "新建语义数据集"}
      width={1040}
      open
      onClose={onClose}
      destroyOnHidden
      extra={<Button type="primary" loading={saving} onClick={() => void save()}>校验并保存</Button>}
    >
      {holder}
      {error && <Alert className="editor-alert" type="error" showIcon message={error} />}
      <div className="editor-section">
        <h3>1. 基本信息与物理表</h3>
        <div className="editor-grid">
          <label>数据集标识（稳定 ID）<Input value={name} disabled={!!record} onChange={(e) => setName(e.target.value)} placeholder="例如 sales" /></label>
          <label>业务名称<Input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="例如 销售订单" /></label>
          <label>数据源<Select value={sourceId} onChange={setSourceId} options={sources.map((source) => ({ value: source.id, label: `${source.name}（${source.engine}）` }))} /></label>
          <label>物理表<Select loading={catalogLoading} value={tableKey || undefined} onChange={changeTable} showSearch optionFilterProp="label" placeholder="选择表" options={catalog?.tables.map((item) => ({ value: `${item.schema_name}.${item.table}`, label: `${item.schema_name}.${item.table}` })) ?? []} /></label>
        </div>
        <label className="editor-description">业务说明<Input.TextArea value={description} onChange={(e) => setDescription(e.target.value)} autoSize={{ minRows: 2, maxRows: 4 }} placeholder="说明每行代表什么、金额口径、时间范围等，帮助模型和用户理解" /></label>
        <Space>
          <span>发布状态</span>
          <Radio.Group value={status} onChange={(e) => setStatus(e.target.value)} options={[{ value: "published", label: "发布后可问数" }, { value: "draft", label: "保存为草稿" }]} optionType="button" />
        </Space>
      </div>

      <div className="editor-section">
        <h3>2. 维度（用于分组、过滤和时间趋势）</h3>
        <label>选择字段<Select mode="multiple" disabled={!table} value={dimensions.map((row) => row.column)} onChange={changeDimensionColumns} options={columns.map((column) => ({ value: column.name, label: `${column.name}（${column.type}）` }))} placeholder="选择要暴露给问数的字段" /></label>
        {dimensions.length > 0 && (
          <Table
            size="small"
            rowKey="column"
            pagination={false}
            dataSource={dimensions}
            columns={[
              { title: "物理字段", dataIndex: "column" },
              { title: "语义 ID", render: (_, row) => <Input value={row.name} onChange={(e) => patchDimension(row.column, { name: e.target.value })} /> },
              { title: "中文名称", render: (_, row) => <Input value={row.label} onChange={(e) => patchDimension(row.column, { label: e.target.value })} /> },
              { title: "时间维度", width: 90, render: (_, row) => <Checkbox checked={row.isTime} onChange={(e) => patchDimension(row.column, { isTime: e.target.checked })} /> },
              { title: "同义词（逗号分隔）", render: (_, row) => <Input value={row.synonyms} onChange={(e) => patchDimension(row.column, { synonyms: e.target.value })} /> },
            ]}
            scroll={{ x: 850 }}
          />
        )}
      </div>

      <div className="editor-section">
        <div className="section-title-row">
          <h3>3. 指标（确定性聚合，不接受自由 SQL）</h3>
          <Button icon={<PlusOutlined />} disabled={!table} onClick={() => setMetrics((rows) => [...rows, { key: Math.max(0, ...rows.map((r) => r.key)) + 1, name: `metric_${rows.length + 1}`, label: "", aggregation: "sum", column: null, unit: "", description: "", synonyms: "" }])}>添加指标</Button>
        </div>
        {metrics.map((metric) => (
          <div className="metric-editor" key={metric.key}>
            <div className="metric-editor-grid">
              <label>指标 ID<Input value={metric.name} onChange={(e) => patchMetric(metric.key, { name: e.target.value })} /></label>
              <label>中文名称<Input value={metric.label} onChange={(e) => patchMetric(metric.key, { label: e.target.value })} /></label>
              <label>聚合方式<Select value={metric.aggregation} onChange={(value) => patchMetric(metric.key, { aggregation: value, column: value === "count" ? null : metric.column })} options={AGGREGATIONS.map((item) => ({ value: item.value, label: item.label }))} /></label>
              <label>字段<Select disabled={metric.aggregation === "count"} value={metric.column ?? undefined} onChange={(value) => patchMetric(metric.key, { column: value })} options={columns.map((column) => ({ value: column.name, label: `${column.name}（${column.type}）` }))} placeholder={metric.aggregation === "count" ? "全行计数无需字段" : "选择字段"} /></label>
              <label>单位<Input value={metric.unit} onChange={(e) => patchMetric(metric.key, { unit: e.target.value })} placeholder="元 / 单 / 个" /></label>
              <label>同义词<Input value={metric.synonyms} onChange={(e) => patchMetric(metric.key, { synonyms: e.target.value })} /></label>
            </div>
            <label>口径说明<Input value={metric.description} onChange={(e) => patchMetric(metric.key, { description: e.target.value })} /></label>
            <Button type="text" danger icon={<DeleteOutlined />} onClick={() => setMetrics((rows) => rows.filter((row) => row.key !== metric.key))}>移除指标</Button>
          </div>
        ))}
      </div>
      <Alert type="info" showIcon message="保存时后端会再次校验物理表、字段和语义引用；问数执行时还会应用权限与只读检查。" />
    </Drawer>
  );
}
