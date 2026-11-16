import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Plus, Mail, Pencil, BarChart3, Copy, Trash2 } from "lucide-react";
import api from "../../lib/api";
import { Button } from "../../components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../../components/ui/table";
import { CampaignEditor } from "./CampaignEditor";
import { CampaignReport } from "./CampaignReport";
import { CampaignSubscribers } from "./CampaignSubscribers";
import { CampaignSettings } from "./CampaignSettings";
import { CampaignStatusBadge, SEGMENT_LABELS, fmtDate, pct } from "./campaignShared";

const SUBVIEWS = [["campaigns", "Campaigns"], ["subscribers", "Subscribers"], ["settings", "Settings"]];

const CampaignRow = ({ c, onEdit, onReport, onDuplicate, onDelete }) => {
  const s = c.stats || {};
  const sent = c.status === "sent" || c.status === "sending" || c.status === "cancelled";
  return (
    <TableRow data-testid={`campaign-row-${c.id}`}>
      <TableCell>
        <button type="button" onClick={() => (sent ? onReport(c) : onEdit(c))} className="text-left" data-testid={`campaign-open-${c.id}`}>
          <span className="font-medium text-[#1A1A1A] block">{c.name}</span>
          <span className="text-xs text-[#6E675F] block truncate max-w-[280px]">{c.subject || "No subject yet"}</span>
        </button>
      </TableCell>
      <TableCell><CampaignStatusBadge status={c.status} /></TableCell>
      <TableCell className="text-xs">{SEGMENT_LABELS[c.segment]}</TableCell>
      <TableCell className="text-xs">{sent ? `${s.sent || 0}/${s.recipients || 0}` : "—"}</TableCell>
      <TableCell className="text-xs">{sent ? pct(s.unique_opens || 0, s.sent || 0) : "—"}</TableCell>
      <TableCell className="text-xs">{sent ? pct(s.unique_clicks || 0, s.sent || 0) : "—"}</TableCell>
      <TableCell className="text-xs">{sent ? s.unsubscribes || 0 : "—"}</TableCell>
      <TableCell className="text-xs">{c.status === "scheduled" ? `Scheduled ${fmtDate(c.scheduled_at)}` : fmtDate(c.finished_at || c.started_at || c.updated_at)}</TableCell>
      <TableCell className="text-right whitespace-nowrap">
        {sent ? (
          <Button size="sm" variant="outline" onClick={() => onReport(c)} data-testid={`campaign-report-${c.id}`} title="Report"><BarChart3 className="w-4 h-4" /></Button>
        ) : (
          <Button size="sm" variant="outline" onClick={() => onEdit(c)} data-testid={`campaign-edit-${c.id}`} title="Edit"><Pencil className="w-4 h-4" /></Button>
        )}
        <Button size="sm" variant="outline" onClick={() => onDuplicate(c)} data-testid={`campaign-duplicate-${c.id}`} title="Duplicate" className="ml-1"><Copy className="w-4 h-4" /></Button>
        {!sent && (
          <Button size="sm" variant="outline" onClick={() => onDelete(c)} data-testid={`campaign-delete-${c.id}`} title="Delete" className="ml-1 text-red-700 border-red-200 hover:bg-red-50"><Trash2 className="w-4 h-4" /></Button>
        )}
      </TableCell>
    </TableRow>
  );
};

export const AdminCampaigns = () => {
  const [sub, setSub] = useState("campaigns");
  const [campaigns, setCampaigns] = useState([]);
  const [segments, setSegments] = useState([]);
  const [products, setProducts] = useState([]);
  const [bundles, setBundles] = useState([]);
  const [mode, setMode] = useState({ view: "list" });

  const load = useCallback(() => {
    api.get("/admin/campaigns").then(({ data }) => setCampaigns(data)).catch(() => {});
    api.get("/admin/campaigns/segments").then(({ data }) => setSegments(data.segments)).catch(() => {});
  }, []);
  useEffect(() => {
    load();
    api.get("/products").then(({ data }) => setProducts(data)).catch(() => {});
    api.get("/admin/bundles").then(({ data }) => setBundles(data)).catch(() => {});
  }, [load]);
  useEffect(() => {
    if (mode.view !== "list" || !campaigns.some((c) => c.status === "sending")) return undefined;
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [campaigns, mode.view, load]);

  const openEdit = async (c) => {
    const { data } = await api.get(`/admin/campaigns/${c.id}`);
    setMode({ view: "edit", campaign: data });
  };
  const duplicate = async (c) => {
    const { data: full } = await api.get(`/admin/campaigns/${c.id}`);
    const copy = Object.fromEntries(["subject", "preheader", "headline", "body", "button_text", "button_url", "hero_image_url", "product_ids", "segment"].map((k) => [k, full[k]]));
    const { data } = await api.post("/admin/campaigns", { ...copy, name: `${c.name} (copy)` });
    load();
    setMode({ view: "edit", campaign: data });
  };
  const remove = async (c) => {
    if (!window.confirm(`Delete the campaign "${c.name}"?`)) return;
    try {
      await api.delete(`/admin/campaigns/${c.id}`);
      toast.success("Campaign deleted");
      load();
    } catch (e) { toast.error(e.response?.data?.detail || "Could not delete"); }
  };

  if (mode.view === "edit") {
    return <CampaignEditor campaign={mode.campaign} products={products} bundles={bundles} segments={segments} onBack={() => { setMode({ view: "list" }); load(); }} onChanged={load} />;
  }
  if (mode.view === "report") {
    return <CampaignReport campaignId={mode.campaign.id} onBack={() => { setMode({ view: "list" }); load(); }} />;
  }

  return (
    <div data-testid="admin-campaigns">
      <div className="flex items-center justify-between gap-3 mb-6 flex-wrap">
        <div className="flex items-center gap-1" data-testid="campaign-subnav">
          {SUBVIEWS.map(([k, label]) => (
            <button key={k} type="button" onClick={() => setSub(k)} data-testid={`campaign-subnav-${k}`}
              className={`px-3 py-1.5 text-xs tracking-[0.15em] uppercase font-semibold border rounded-none transition-colors ${sub === k ? "bg-[#1A1A1A] text-white border-[#1A1A1A]" : "border-[#DDD7CF] text-[#6E675F] hover:bg-[#F3EFE9]"}`}>
              {label}
            </button>
          ))}
        </div>
        {sub === "campaigns" && (
          <Button onClick={() => setMode({ view: "edit", campaign: null })} data-testid="new-campaign-button" className="bg-[#8C7B6B] hover:bg-[#75665A]">
            <Plus className="w-4 h-4 mr-1" /> New campaign
          </Button>
        )}
      </div>

      {sub === "subscribers" && <CampaignSubscribers />}
      {sub === "settings" && <CampaignSettings />}
      {sub === "campaigns" && (campaigns.length === 0 ? (
        <div className="text-center py-20 border border-dashed border-[#DDD7CF] rounded-lg" data-testid="campaigns-empty">
          <Mail className="w-10 h-10 text-[#8C7B6B] mx-auto mb-4" />
          <p className="text-[#6E675F]">No campaigns yet — write your first email to {segments.find((s) => s.key === "all")?.count ?? "your"} subscribers.</p>
        </div>
      ) : (
        <div className="border border-[#DDD7CF] rounded-lg bg-white overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Campaign</TableHead><TableHead>Status</TableHead><TableHead>Audience</TableHead><TableHead>Delivered</TableHead><TableHead>Opens</TableHead><TableHead>Clicks</TableHead><TableHead>Unsubs</TableHead><TableHead>When</TableHead><TableHead />
              </TableRow>
            </TableHeader>
            <TableBody data-testid="campaign-rows">
              {campaigns.map((c) => (
                <CampaignRow key={c.id} c={c} onEdit={openEdit} onReport={(x) => setMode({ view: "report", campaign: x })} onDuplicate={duplicate} onDelete={remove} />
              ))}
            </TableBody>
          </Table>
        </div>
      ))}
    </div>
  );
};
