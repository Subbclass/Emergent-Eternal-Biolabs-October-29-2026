import { useCallback, useEffect, useState } from "react";
import { ArrowLeft, RefreshCw } from "lucide-react";
import api from "../../lib/api";
import { Input } from "../../components/ui/input";
import { Button } from "../../components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../../components/ui/table";
import { CampaignStatusBadge, SEGMENT_LABELS, fmtDate, pct } from "./campaignShared";

const Stat = ({ label, value, sub, testid }) => (
  <div className="border border-[#DDD7CF] bg-white rounded-lg p-4" data-testid={testid}>
    <p className="text-[10px] tracking-[0.2em] uppercase text-[#6E675F]">{label}</p>
    <p className="text-2xl font-semibold text-[#1A1A1A] mt-1">{value}</p>
    {sub && <p className="text-xs text-[#9A9088] mt-0.5">{sub}</p>}
  </div>
);

const SEND_STATUS = { sent: "text-emerald-800", failed: "text-red-700", skipped: "text-[#9A9088]", queued: "text-amber-700" };

// Per-campaign results: delivery, opens, clicks, unsubscribes and the per-recipient table.
export const CampaignReport = ({ campaignId, onBack }) => {
  const [c, setC] = useState(null);
  const [rows, setRows] = useState([]);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");

  const load = useCallback(async () => {
    const [a, b] = await Promise.all([
      api.get(`/admin/campaigns/${campaignId}`),
      api.get(`/admin/campaigns/${campaignId}/recipients`, { params: { q, status } }),
    ]);
    setC(a.data);
    setRows(b.data.rows);
  }, [campaignId, q, status]);

  useEffect(() => { load().catch(() => {}); }, [load]);
  useEffect(() => {
    if (c?.status !== "sending") return undefined;
    const t = setInterval(() => load().catch(() => {}), 4000);
    return () => clearInterval(t);
  }, [c?.status, load]);

  if (!c) return null;
  const s = c.stats || {};
  return (
    <div data-testid="campaign-report">
      <div className="flex items-center justify-between gap-3 mb-6 flex-wrap">
        <div className="flex items-center gap-3">
          <Button variant="outline" size="sm" onClick={onBack} data-testid="campaign-report-back"><ArrowLeft className="w-4 h-4 mr-1" /> Campaigns</Button>
          <h2 className="font-display uppercase tracking-wide text-[#1A1A1A]">{c.name}</h2>
          <CampaignStatusBadge status={c.status} />
        </div>
        <Button variant="outline" size="sm" onClick={load} data-testid="campaign-report-refresh"><RefreshCw className="w-4 h-4 mr-1" /> Refresh</Button>
      </div>
      <p className="text-sm text-[#6E675F] mb-5" data-testid="campaign-report-meta">
        Subject “{c.subject}” · {SEGMENT_LABELS[c.segment]} · {c.status === "scheduled" ? `scheduled for ${fmtDate(c.scheduled_at)}` : `started ${fmtDate(c.started_at)}`}{c.finished_at ? ` · finished ${fmtDate(c.finished_at)}` : ""}
      </p>
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3 mb-8">
        <Stat label="Delivered" value={`${s.sent || 0}/${s.recipients || 0}`} sub={`${s.failed || 0} failed · ${s.skipped || 0} skipped`} testid="campaign-stat-delivered" />
        <Stat label="Opened" value={pct(s.unique_opens || 0, s.sent || 0)} sub={`${s.unique_opens || 0} people · ${s.opens || 0} opens`} testid="campaign-stat-opens" />
        <Stat label="Clicked" value={pct(s.unique_clicks || 0, s.sent || 0)} sub={`${s.unique_clicks || 0} people · ${s.clicks || 0} clicks`} testid="campaign-stat-clicks" />
        <Stat label="Unsubscribed" value={s.unsubscribes || 0} sub={pct(s.unsubscribes || 0, s.sent || 0)} testid="campaign-stat-unsubs" />
        <Stat label="Click-to-open" value={pct(s.unique_clicks || 0, s.unique_opens || 0)} testid="campaign-stat-cto" />
      </div>

      <div className="flex items-center gap-2 mb-3 flex-wrap">
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search email…" data-testid="campaign-recipient-search" className="max-w-xs" />
        <select value={status} onChange={(e) => setStatus(e.target.value)} data-testid="campaign-recipient-filter" className="h-10 border border-[#DDD7CF] rounded-md bg-white px-3 text-sm">
          <option value="">All</option>
          {["sent", "queued", "failed", "skipped"].map((v) => <option key={v} value={v}>{v}</option>)}
        </select>
        <span className="text-sm text-[#6E675F]">{rows.length} recipient{rows.length === 1 ? "" : "s"}</span>
      </div>
      <div className="border border-[#DDD7CF] rounded-lg bg-white overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Email</TableHead><TableHead>Status</TableHead><TableHead>Sent</TableHead><TableHead>Opened</TableHead><TableHead>Clicks</TableHead><TableHead>Unsubscribed</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody data-testid="campaign-recipient-rows">
            {rows.map((r) => (
              <TableRow key={r.id} data-testid={`campaign-recipient-${r.id}`}>
                <TableCell className="font-mono text-xs">{r.email}</TableCell>
                <TableCell className={`text-xs uppercase tracking-wide font-semibold ${SEND_STATUS[r.status] || ""}`} title={r.error || ""}>{r.status}{r.error ? ` · ${r.error}` : ""}</TableCell>
                <TableCell className="text-xs">{fmtDate(r.sent_at)}</TableCell>
                <TableCell className="text-xs">{r.opened_at ? fmtDate(r.opened_at) : "—"}</TableCell>
                <TableCell className="text-xs">{r.clicks || 0}</TableCell>
                <TableCell className="text-xs">{r.unsubscribed_at ? fmtDate(r.unsubscribed_at) : "—"}</TableCell>
              </TableRow>
            ))}
            {rows.length === 0 && <TableRow><TableCell colSpan={6} className="text-center text-sm text-[#6E675F] py-8">No recipients yet.</TableCell></TableRow>}
          </TableBody>
        </Table>
      </div>
    </div>
  );
};
