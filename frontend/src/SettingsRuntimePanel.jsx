import { Link } from "react-router-dom";
import { useAuth } from "./AuthContext.jsx";
import AutopilotStatus from "./AutopilotStatus.jsx";
import RuntimeLogBar from "./RuntimeLogBar.jsx";
import "./SettingsRuntimePanel.css";

export default function SettingsRuntimePanel({ userId, onNavigate, onSetup }) {
  const { isAdmin } = useAuth();
  return <section className="sva-settings-runtime" aria-label="运行状态与日志">
    <AutopilotStatus userId={userId} compact onNavigate={onNavigate} onSetup={onSetup} />
    <RuntimeLogBar userId={userId} variant="card" defaultExpanded />
    {isAdmin ? <Link to="/data" onClick={onNavigate}>管理采集计划与资源限额</Link> : null}
  </section>;
}
