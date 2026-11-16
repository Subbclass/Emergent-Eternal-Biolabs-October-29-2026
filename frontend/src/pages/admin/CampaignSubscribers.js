import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { RefreshCw, UserPlus, UserX, ShieldOff } from "lucide-react";
import api from "../../lib/api";
import { Input } from "../../components/ui/input";
import { Label } from "../../components/ui/label";
import { Button } from "../../components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../../components/ui/table";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "../../components/ui/dialog";
import { fmtDate } from "./campaignShared";

const SOURCE = { customer: "Customer", signup: "Sign-up form", manual: "Added by admin", account: "Account" };

const AddSubscriberDialog = ({ open, onOpenChange, onAdded }) => {
  const [form, setForm] = useState({ email: "", name: "", consent_note: "" });
  const [busy, setBusy] = useState(false);
  const add = async () => {
    setBusy(true);
    try {
      await api.post("/admin/subscribers", form);
      toast.success("Subscriber added");
      setForm({ email: "", name: "", consent_note: "" });
      onOpenChange(false);
      onAdded();
    } catch (e) {
      toast.error(e.response?.data?.detail || "Could not add subscriber");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md" data-testid="add-subscriber-dialog">
        <DialogHeader>
          <DialogTitle className="font-display uppercase tracking-wide">Add subscriber</DialogTitle>
          <DialogDescription>Only add people who asked to hear from you. Record how they consented — it's kept with the address (CASL).</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div><Label>Email</Label><Input value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} data-testid="add-subscriber-email" /></div>
          <div><Label>Name (optional)</Label><Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} data-testid="add-subscriber-name" /></div>
          <div><Label>How did they consent?</Label><Input value={form.consent_note} onChange={(e) => setForm({ ...form, consent_note: e.target.value })} placeholder="e.g. asked by email on June 2" data-testid="add-subscriber-consent" /></div>
          <Button onClick={add} disabled={busy || !form.email || form.consent_note.trim().length < 5} data-testid="add-subscriber-save" className="w-full bg-[#8C7B6B] hover:bg-[#75665A]">Add to list</Button>
        </div>
      </DialogContent>
    </Dialog>
  );
};

export const CampaignSubscribers = () => {
  const [view, setView] = useState("subscribers");
  const [data, setData] = useState({ rows: [], subscribed: 0, unsubscribed: 0 });
  const [suppressions, setSuppressions] = useState([]);
  const [q, setQ] = useState("");
  const [adding, setAdding] = useState(false);

  const load = useCallback(async () => {
    const [a, b] = await Promise.all([api.get("/admin/subscribers", { params: { q } }), api.get("/admin/suppressions", { params: { q } })]);
    setData(a.data);
    setSuppressions(b.data);
  }, [q]);
  useEffect(() => { load().catch(() => {}); }, [load]);

  const unsubscribe = async (r) => {
    if (!window.confirm(`Unsubscribe ${r.email}? They will never receive campaigns again unless they re-subscribe themselves.`)) return;
    try {
      await api.post(`/admin/subscribers/${r.id}/unsubscribe`);
      toast.success("Unsubscribed and added to the do-not-email list");
      load();
    } catch { toast.error("Could not unsubscribe"); }
  };

  const sync = async () => {
    const { data: d } = await api.post("/admin/subscribers/sync");
    toast.success(d.added ? `${d.added} new customer${d.added === 1 ? "" : "s"} added` : "List already up to date");
    load();
  };

  return (
    <div data-testid="campaign-subscribers">
      <div className="flex items-center justify-between gap-3 mb-5 flex-wrap">
        <div className="flex items-center gap-2">
          <Button variant={view === "subscribers" ? "default" : "outline"} size="sm" onClick={() => setView("subscribers")} data-testid="subscribers-view-active" className={view === "subscribers" ? "bg-[#1A1A1A]" : ""}>
            Subscribed <span className="ml-1.5 text-xs opacity-70">{data.subscribed}</span>
          </Button>
          <Button variant={view === "suppressed" ? "default" : "outline"} size="sm" onClick={() => setView("suppressed")} data-testid="subscribers-view-suppressed" className={view === "suppressed" ? "bg-[#1A1A1A]" : ""}>
            <ShieldOff className="w-4 h-4 mr-1" /> Do-not-email <span className="ml-1.5 text-xs opacity-70">{data.unsubscribed}</span>
          </Button>
        </div>
        <div className="flex items-center gap-2">
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search email or name…" data-testid="subscribers-search" className="w-56" />
          <Button variant="outline" size="sm" onClick={sync} data-testid="subscribers-sync"><RefreshCw className="w-4 h-4 mr-1" /> Sync customers</Button>
          <Button size="sm" onClick={() => setAdding(true)} data-testid="subscribers-add" className="bg-[#8C7B6B] hover:bg-[#75665A]"><UserPlus className="w-4 h-4 mr-1" /> Add</Button>
        </div>
      </div>

      {view === "subscribers" ? (
        <div className="border border-[#DDD7CF] rounded-lg bg-white overflow-x-auto">
          <Table>
            <TableHeader><TableRow><TableHead>Email</TableHead><TableHead>Name</TableHead><TableHead>Source</TableHead><TableHead>Orders</TableHead><TableHead>Last order</TableHead><TableHead>Joined</TableHead><TableHead>Status</TableHead><TableHead /></TableRow></TableHeader>
            <TableBody data-testid="subscriber-rows">
              {data.rows.map((r) => (
                <TableRow key={r.id} data-testid={`subscriber-row-${r.id}`}>
                  <TableCell className="font-mono text-xs">{r.email}</TableCell>
                  <TableCell className="text-sm">{r.name || "—"}</TableCell>
                  <TableCell className="text-xs">{SOURCE[r.source] || r.source}</TableCell>
                  <TableCell className="text-xs">{r.orders}</TableCell>
                  <TableCell className="text-xs">{r.last_order_at ? fmtDate(r.last_order_at) : "—"}</TableCell>
                  <TableCell className="text-xs">{fmtDate(r.created_at)}</TableCell>
                  <TableCell className={`text-xs uppercase tracking-wide font-semibold ${r.status === "subscribed" ? "text-emerald-800" : "text-red-700"}`}>{r.status}</TableCell>
                  <TableCell className="text-right">
                    {r.status === "subscribed" && (
                      <Button variant="outline" size="sm" onClick={() => unsubscribe(r)} data-testid={`subscriber-unsubscribe-${r.id}`} className="text-red-700 border-red-200 hover:bg-red-50" title="Unsubscribe"><UserX className="w-4 h-4" /></Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
              {data.rows.length === 0 && <TableRow><TableCell colSpan={8} className="text-center text-sm text-[#6E675F] py-8">No subscribers match.</TableCell></TableRow>}
            </TableBody>
          </Table>
        </div>
      ) : (
        <div>
          <p className="text-sm text-[#6E675F] mb-3" data-testid="suppression-note">
            Permanent do-not-email list. Every send checks it; re-syncing customers or re-adding an address never overrides it. Only the person can opt back in — through the sign-up form (they receive a confirmation link) or their account page.
          </p>
          <div className="border border-[#DDD7CF] rounded-lg bg-white overflow-x-auto">
            <Table>
              <TableHeader><TableRow><TableHead>Email</TableHead><TableHead>How</TableHead><TableHead>Details</TableHead><TableHead>When</TableHead></TableRow></TableHeader>
              <TableBody data-testid="suppression-rows">
                {suppressions.map((s) => (
                  <TableRow key={s.id} data-testid={`suppression-row-${s.id}`}>
                    <TableCell className="font-mono text-xs">{s.email}</TableCell>
                    <TableCell className="text-xs">{s.source || s.reason}</TableCell>
                    <TableCell className="text-xs text-[#6E675F]">{s.details || "—"}</TableCell>
                    <TableCell className="text-xs">{fmtDate(s.created_at)}</TableCell>
                  </TableRow>
                ))}
                {suppressions.length === 0 && <TableRow><TableCell colSpan={4} className="text-center text-sm text-[#6E675F] py-8">Nobody has unsubscribed.</TableCell></TableRow>}
              </TableBody>
            </Table>
          </div>
        </div>
      )}
      <AddSubscriberDialog open={adding} onOpenChange={setAdding} onAdded={load} />
    </div>
  );
};
