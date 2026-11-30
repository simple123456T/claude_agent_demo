import { useEffect, useMemo, useState } from "react";
import { Alert, Card, Select, Tabs, Typography } from "antd";
import { useAuth } from "../auth";
import { DataSourcesPanel } from "../components/DataSourcesPanel";
import { SemanticDatasetsPanel } from "../components/SemanticDatasetsPanel";

export function DataManagementPage() {
  const { me } = useAuth();
  const workspaces = useMemo(
    () => (me?.workspaces ?? []).filter((workspace) =>
      workspace.permissions.includes("datasource:manage") || workspace.permissions.includes("semantic:manage"),
    ),
    [me],
  );
  const [workspaceId, setWorkspaceId] = useState(workspaces[0]?.id);
  const [tab, setTab] = useState("sources");
  const workspace = workspaces.find((item) => item.id === workspaceId);
  const canSources = workspace?.permissions.includes("datasource:manage") ?? false;
  const canSemantics = workspace?.permissions.includes("semantic:manage") ?? false;

  useEffect(() => {
    if (!workspaces.some((item) => item.id === workspaceId)) setWorkspaceId(workspaces[0]?.id);
  }, [workspaces, workspaceId]);

  useEffect(() => {
    if (!canSources && canSemantics) setTab("semantics");
    if (!canSemantics && canSources) setTab("sources");
  }, [canSources, canSemantics]);

  if (!workspace) {
    return <Alert type="info" showIcon message="你没有数据源或语义管理权限" />;
  }

  return (
    <div className="management-page">
      <section className="page-heading">
        <div>
          <Typography.Title level={2}>数据与语义</Typography.Title>
          <Typography.Paragraph>
            连接真实数据库，把物理表定义成业务可理解、可授权、可问数的数据集。
          </Typography.Paragraph>
        </div>
        <Select
          value={workspace.id}
          onChange={setWorkspaceId}
          style={{ minWidth: 180 }}
          options={workspaces.map((item) => ({ value: item.id, label: item.name }))}
        />
      </section>
      <Card>
        <Tabs
          activeKey={tab}
          onChange={setTab}
          items={[
            ...(canSources ? [{ key: "sources", label: "数据源连接", children: <DataSourcesPanel workspaceId={workspace.id} /> }] : []),
            ...(canSemantics ? [{ key: "semantics", label: "语义数据集", children: <SemanticDatasetsPanel workspaceId={workspace.id} /> }] : []),
          ]}
        />
      </Card>
    </div>
  );
}
