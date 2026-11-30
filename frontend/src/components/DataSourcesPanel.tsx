import { useCallback, useEffect, useState } from "react";
import {
  ApiOutlined,
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  ThunderboltOutlined,
} from "@ant-design/icons";
import {
  Alert,
  Badge,
  Button,
  Drawer,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  Tag,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { ApiError } from "../api/client";
import {
  createDataSource,
  deleteDataSource,
  listDataSources,
  readSourceCatalog,
  testDataSource,
  updateDataSource,
} from "../api/admin";
import type { DataSource, DataSourceInput, SourceCatalog } from "../api/admin";

const ENGINE_LABELS = { postgres: "PostgreSQL", mysql: "MySQL", clickhouse: "ClickHouse" };
const DEFAULT_PORTS = { postgres: 5432, mysql: 3306, clickhouse: 8123 };

export function DataSourcesPanel({ workspaceId }: { workspaceId: string }) {
  const [sources, setSources] = useState<DataSource[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<DataSource | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState<string | null>(null);
  const [catalog, setCatalog] = useState<SourceCatalog | null>(null);
  const [catalogSource, setCatalogSource] = useState<DataSource | null>(null);
  const [form] = Form.useForm<DataSourceInput>();
  const [messageApi, holder] = message.useMessage();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setSources(await listDataSources(workspaceId));
      setError(null);
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : "读取数据源失败");
    } finally {
      setLoading(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    void load();
  }, [load]);

  const openCreate = () => {
    setEditing(null);
    form.setFieldsValue({
      name: "",
      engine: "postgres",
      host: "127.0.0.1",
      port: 5432,
      database: "",
      username: "",
      password: "",
      schemas: [],
    });
    setFormOpen(true);
  };

  const openEdit = (source: DataSource) => {
    setEditing(source);
    form.setFieldsValue({ ...source, password: "" });
    setFormOpen(true);
  };

  const save = async () => {
    const values = await form.validateFields();
    setSaving(true);
    try {
      const body = { ...values, password: values.password || undefined };
      if (editing) {
        await updateDataSource(workspaceId, editing.id, body);
        messageApi.success("数据源已更新");
      } else {
        await createDataSource(workspaceId, body as DataSourceInput);
        messageApi.success("数据源已创建，请测试连接");
      }
      setFormOpen(false);
      await load();
    } catch (failure) {
      messageApi.error(failure instanceof ApiError ? failure.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const test = async (source: DataSource) => {
    setTesting(source.id);
    try {
      const result = await testDataSource(workspaceId, source.id);
      if (result.ok) messageApi.success(`连接成功（${result.latency_ms} ms）`);
      else messageApi.error(`连接失败：${result.error ?? "未知错误"}`);
      await load();
    } catch (failure) {
      messageApi.error(failure instanceof ApiError ? failure.message : "测试失败");
    } finally {
      setTesting(null);
    }
  };

  const showCatalog = async (source: DataSource) => {
    setCatalogSource(source);
    setCatalog(null);
    try {
      setCatalog(await readSourceCatalog(workspaceId, source.id));
    } catch (failure) {
      messageApi.error(failure instanceof ApiError ? failure.message : "读取表结构失败");
    }
  };

  const columns: ColumnsType<DataSource> = [
    {
      title: "数据源",
      key: "name",
      render: (_, row) => (
        <Space direction="vertical" size={2}>
          <strong>{row.name}</strong>
          <span className="muted">{ENGINE_LABELS[row.engine]}</span>
        </Space>
      ),
    },
    {
      title: "连接",
      key: "connection",
      render: (_, row) => (
        <span className="connection-text">
          {row.host}:{row.port} / {row.database}
        </span>
      ),
    },
    {
      title: "Schema",
      dataIndex: "schemas",
      render: (schemas: string[]) => (
        <Space size={[4, 4]} wrap>
          {schemas.map((schema) => <Tag key={schema}>{schema}</Tag>)}
        </Space>
      ),
    },
    {
      title: "最近测试",
      key: "test",
      render: (_, row) => {
        if (row.last_test_ok === null) return <Tag>未测试</Tag>;
        return (
          <Badge
            status={row.last_test_ok ? "success" : "error"}
            text={row.last_test_ok ? "连接正常" : `失败 · ${row.last_test_error ?? ""}`}
          />
        );
      },
    },
    {
      title: "操作",
      key: "actions",
      width: 290,
      render: (_, row) => (
        <Space wrap size={4}>
          <Button size="small" icon={<ThunderboltOutlined />} loading={testing === row.id} onClick={() => void test(row)}>
            测试
          </Button>
          <Button size="small" icon={<ApiOutlined />} onClick={() => void showCatalog(row)}>表结构</Button>
          <Button size="small" icon={<EditOutlined />} onClick={() => openEdit(row)}>编辑</Button>
          <Popconfirm
            title="删除数据源？"
            description="仍被语义数据集使用的数据源不能删除。"
            okText="删除"
            okButtonProps={{ danger: true }}
            cancelText="取消"
            onConfirm={async () => {
              try {
                await deleteDataSource(workspaceId, row.id);
                messageApi.success("已删除");
                await load();
              } catch (failure) {
                messageApi.error(failure instanceof ApiError ? failure.message : "删除失败");
              }
            }}
          >
            <Button size="small" danger type="text" icon={<DeleteOutlined />} aria-label={`删除 ${row.name}`} />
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
          <strong>数据源连接</strong>
          <p>密码加密保存，接口不回显。可连接的主机由服务端白名单控制。</p>
        </div>
        <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>添加数据源</Button>
      </div>
      {error && <Alert type="error" showIcon message={error} />}
      <Table<DataSource> rowKey="id" loading={loading} columns={columns} dataSource={sources} pagination={false} scroll={{ x: 1050 }} />

      <Modal
        title={editing ? "编辑数据源" : "添加数据源"}
        open={formOpen}
        onCancel={() => setFormOpen(false)}
        onOk={() => void save()}
        confirmLoading={saving}
        okText="保存"
        cancelText="取消"
        destroyOnHidden={false}
      >
        <Alert type="info" showIcon message="请使用只有目标表 SELECT 权限的数据库账号；应用校验不能替代数据库权限。" />
        <Form<DataSourceInput> form={form} layout="vertical" requiredMark="optional" className="source-form">
          <Form.Item name="name" label="名称" rules={[{ required: true, max: 80 }]}>
            <Input placeholder="例如：销售分析库" />
          </Form.Item>
          <Form.Item name="engine" label="数据库类型" rules={[{ required: true }]}>
            <Select
              disabled={!!editing}
              onChange={(engine: "postgres" | "mysql" | "clickhouse") => form.setFieldValue("port", DEFAULT_PORTS[engine])}
              options={Object.entries(ENGINE_LABELS).map(([value, label]) => ({ value, label }))}
            />
          </Form.Item>
          <Space.Compact className="host-port">
            <Form.Item name="host" label="主机" rules={[{ required: true }]} className="host-field">
              <Input placeholder="db.internal 或 127.0.0.1" autoComplete="off" />
            </Form.Item>
            <Form.Item name="port" label="端口" rules={[{ required: true }]}>
              <InputNumber min={1} max={65535} />
            </Form.Item>
          </Space.Compact>
          <Form.Item name="database" label="数据库" rules={[{ required: true, pattern: /^[A-Za-z_][A-Za-z0-9_]{0,62}$/ }]}>
            <Input placeholder="数据库名" autoComplete="off" />
          </Form.Item>
          <Form.Item name="username" label="只读账号" rules={[{ required: true }]}>
            <Input autoComplete="off" />
          </Form.Item>
          <Form.Item
            name="password"
            label="密码"
            extra={editing ? "留空则保持原密码不变" : undefined}
            rules={editing ? [] : [{ required: true, message: "请输入密码" }]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Form.Item name="schemas" label="允许使用的 Schema" extra="留空使用默认：PostgreSQL 为 public，MySQL/ClickHouse 为当前数据库">
            <Select mode="tags" tokenSeparators={[",", "，"]} placeholder="例如：datagent_demo" />
          </Form.Item>
        </Form>
      </Modal>

      <Drawer
        title={catalogSource ? `表结构 · ${catalogSource.name}` : "表结构"}
        width={720}
        open={catalogSource !== null}
        onClose={() => setCatalogSource(null)}
      >
        {!catalog ? (
          <SkeletonCatalog />
        ) : (
          <>
            <Alert type="info" showIcon message={`仅展示已授权 Schema；共 ${catalog.tables.length} 张表${catalog.truncated ? "（已达展示上限）" : ""}。没有读取业务数据行。`} />
            <div className="catalog-tables">
              {catalog.tables.map((table) => (
                <details key={`${table.schema_name}.${table.table}`}>
                  <summary><strong>{table.schema_name}.{table.table}</strong><Tag>{table.columns.length} 列</Tag></summary>
                  <Table
                    size="small"
                    rowKey="name"
                    pagination={false}
                    dataSource={table.columns}
                    columns={[
                      { title: "字段", dataIndex: "name" },
                      { title: "类型", dataIndex: "type" },
                      { title: "可空", dataIndex: "nullable", render: (v: boolean) => (v ? "是" : "否") },
                    ]}
                  />
                </details>
              ))}
            </div>
          </>
        )}
      </Drawer>
    </div>
  );
}

function SkeletonCatalog() {
  return <Alert type="info" showIcon message="正在读取表结构…" />;
}
