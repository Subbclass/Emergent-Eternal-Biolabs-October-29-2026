import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { ArrowLeft, Save, Send, CalendarClock, FlaskConical, Loader2, XCircle } from "lucide-react";
import api from "../../lib/api";
import { Input } from "../../components/ui/input";
import { Label } from "../../components/ui/label";
import { Button } from "../../components/ui/button";
import { Textarea } from "../../components/ui/textarea";
import { Checkbox } from "../../components/ui/checkbox";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "../../components/ui/alert-dialog";
import { ImageUploader } from "./AdminProducts";
import { CampaignAIDraft } from "./CampaignAIDraft";
import { CampaignStatusBadge, SEGMENT_LABELS, fmtDate } from "./campaignShared";

const EMPTY = { name: "", subject: "", preheader: "", headline: "", body: "", button_text: "", button_url: "", hero_image_url: "", product_ids: [], segment: "all" };
const EDITABLE = ["draft", "scheduled", "cancelled", "failed"];

const Field = ({ label, hint, children }) => (
  <div>
    <Label className="text-xs tracking-[0.15em] uppercase text-[#6E675F]">{label}</Label>
    <div className="mt-1">{children}</div>
    {hint && <p className="text-[11px] text-[#9A9088] mt-1">{hint}</p>}
  </div>
);

const FeaturedPicker = ({ products, bundles, value, onChange }) => {
  const toggle = (id) => {
    if (value.includes(id)) return onChange(value.filter((x) => x !== id));
    if (value.length >= 6) return toast.error("Up to 6 featured items");
    onChange([...value, id]);
  };
  const Row = ({ id, label }) => (
    <label className="flex items-center gap-2 py-1 text-sm cursor-pointer" data-testid={`campaign-featured-${id}`}>
      <Checkbox checked={value.includes(id)} onCheckedChange={() => toggle(id)} />
      <span className="truncate">{label}</span>
    </label>
  );
  return (
    <div className="border border-[#DDD7CF] rounded-md bg-white max-h-44 overflow-y-auto px-3 py-1" data-testid="campaign-featured-picker">
      {bundles.length > 0 && <p className="text-[10px] tracking-[0.15em] uppercase text-[#9A9088] mt-2">Bundles</p>}
      {bundles.map((b) => <Row key={b.id} id={`bundle:${b.id}`} label={`${b.name} (stack)`} />)}
      <p className="text-[10px] tracking-[0.15em] uppercase text-[#9A9088] mt-2">Products</p>
      {products.map((p) => <Row key={p.id} id={p.id} label={`${p.name} ${p.dosage || ""} — $${p.price.toFixed(2)}`} />)}
    </div>
  );
};

export const CampaignEditor = ({ campaign, products, bundles, segments, onBack, onChanged }) => {
  const [form, setForm] = useState(campaign ? { ...EMPTY, ...Object.fromEntries(Object.keys(EMPTY).map((k) => [k, campaign[k] ?? EMPTY[k]])) } : EMPTY);
  const [saved, setSaved] = useState(campaign);
  const [preview, setPreview] = useState("");
  const [busy, setBusy] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [when, setWhen] = useState("");
  const previewTimer = useRef(null);
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const locked = saved && !EDITABLE.includes(saved.status);
  const audience = segments.find((s) => s.key === form.segment)?.count ?? 0;

  const refreshPreview = useCallback(() => {
    api.post("/admin/campaigns/preview", { ...form, name: form.name || "Preview" }).then(({ data }) => setPreview(data)).catch(() => {});
  }, [form]);

  useEffect(() => {
    clearTimeout(previewTimer.current);
    previewTimer.current = setTimeout(refreshPreview, 500);
    return () => clearTimeout(previewTimer.current);
  }, [refreshPreview]);

  const save = async () => {
    if (!form.name.trim()) return toast.error("Give the campaign a name");
    setBusy("save");
    try {
      const { data } = saved ? await api.put(`/admin/campaigns/${saved.id}`, form) : await api.post("/admin/campaigns", form);
      setSaved(data);
      onChanged?.();
      toast.success("Campaign saved");
      return data;
    } catch (e) {
      toast.error(e.response?.data?.detail || "Could not save");
      return null;
    } finally {
      setBusy("");
    }
  };

  const action = async (kind, run) => {
    const c = locked ? saved : await save();
    if (!c) return;
    setBusy(kind);
    try {
      const { data } = await run(c);
      if (data?.status) setSaved(data);
      onChanged?.();
      return data;
    } catch (e) {
      toast.error(e.response?.data?.detail || "Something went wrong");
    } finally {
      setBusy("");
    }
  };

  const sendTest = () => action("test", async (c) => {
    const r = await api.post(`/admin/campaigns/${c.id}/test`);
    toast.success(`Test sent to ${r.data.to}`);
    return r;
  });
  const sendNow = () => { setConfirm(false); action("send", async (c) => { const r = await api.post(`/admin/campaigns/${c.id}/send`); toast.success("Sending started"); return r; }); };
  const schedule = () => {
    if (!when) return toast.error("Pick a date and time");
    action("schedule", async (c) => {
      const r = await api.post(`/admin/campaigns/${c.id}/schedule`, { scheduled_at: new Date(when).toISOString() });
      toast.success(`Scheduled for ${fmtDate(r.data.scheduled_at)} — goes out within 15 minutes of that time`);
      return r;
    });
  };
  const cancel = () => action("cancel", async (c) => { const r = await api.post(`/admin/campaigns/${c.id}/cancel`); toast.success(r.data.status === "draft" ? "Schedule removed" : "Sending stopped"); return r; });

  return (
    <div data-testid="campaign-editor">
      <div className="flex items-center justify-between gap-3 mb-6 flex-wrap">
        <div className="flex items-center gap-3">
          <Button variant="outline" size="sm" onClick={onBack} data-testid="campaign-editor-back"><ArrowLeft className="w-4 h-4 mr-1" /> Campaigns</Button>
          <h2 className="font-display uppercase tracking-wide text-[#1A1A1A]">{saved ? saved.name : "New campaign"}</h2>
          {saved && <CampaignStatusBadge status={saved.status} />}
          {saved?.status === "scheduled" && <span className="text-xs text-[#6E675F]" data-testid="campaign-scheduled-for">for {fmtDate(saved.scheduled_at)}</span>}
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          {!locked && (
            <Button variant="outline" size="sm" onClick={save} disabled={!!busy} data-testid="campaign-save-button">
              {busy === "save" ? <Loader2 className="w-4 h-4 mr-1 animate-spin" /> : <Save className="w-4 h-4 mr-1" />} Save draft
            </Button>
          )}
          <Button variant="outline" size="sm" onClick={sendTest} disabled={!!busy} data-testid="campaign-test-button" className="border-[#8C7B6B]">
            {busy === "test" ? <Loader2 className="w-4 h-4 mr-1 animate-spin" /> : <FlaskConical className="w-4 h-4 mr-1 text-[#8C7B6B]" />} Send me a test
          </Button>
          {(saved?.status === "scheduled" || saved?.status === "sending") && (
            <Button variant="outline" size="sm" onClick={cancel} disabled={!!busy} data-testid="campaign-cancel-button" className="text-red-700 border-red-200 hover:bg-red-50">
              <XCircle className="w-4 h-4 mr-1" /> {saved.status === "scheduled" ? "Remove schedule" : "Stop sending"}
            </Button>
          )}
          {!locked && (
            <Button size="sm" onClick={() => setConfirm(true)} disabled={!!busy || !audience} data-testid="campaign-send-button" className="bg-[#1A1A1A] hover:bg-[#8C7B6B]">
              {busy === "send" ? <Loader2 className="w-4 h-4 mr-1 animate-spin" /> : <Send className="w-4 h-4 mr-1" />} Send now to {audience}
            </Button>
          )}
        </div>
      </div>

      {locked && (
        <p className="text-sm text-[#6E675F] mb-4 border border-[#DDD7CF] bg-[#F7F5F2] rounded-md px-4 py-2" data-testid="campaign-locked-note">
          This campaign has been sent and can no longer be edited. Duplicate it from the list to reuse the content.
        </p>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-8">
        <div className="space-y-5">
          {!locked && <CampaignAIDraft productIds={form.product_ids} onDraft={(d) => set(d)} />}
          <fieldset disabled={!!locked} className="space-y-4">
            <Field label="Internal name"><Input value={form.name} onChange={(e) => set({ name: e.target.value })} data-testid="campaign-name" placeholder="June restock" /></Field>
            <Field label="Audience" hint={`${audience} subscriber${audience === 1 ? "" : "s"} right now — recalculated when it sends; unsubscribed addresses are always skipped.`}>
              <select value={form.segment} onChange={(e) => set({ segment: e.target.value })} data-testid="campaign-segment" className="w-full h-10 border border-[#DDD7CF] rounded-md bg-white px-3 text-sm">
                {segments.map((s) => <option key={s.key} value={s.key}>{SEGMENT_LABELS[s.key] || s.label} ({s.count})</option>)}
              </select>
            </Field>
            <Field label="Subject" hint="{first_name} becomes the subscriber's first name (or “there”)."><Input value={form.subject} onChange={(e) => set({ subject: e.target.value })} data-testid="campaign-subject" /></Field>
            <Field label="Preheader" hint="Shown after the subject in most inboxes."><Input value={form.preheader} onChange={(e) => set({ preheader: e.target.value })} data-testid="campaign-preheader" /></Field>
            <Field label="Hero image (optional)"><ImageUploader value={form.hero_image_url} onChange={(url) => set({ hero_image_url: url })} testid="campaign-hero-upload" label="Hero image" /></Field>
            <Field label="Headline"><Input value={form.headline} onChange={(e) => set({ headline: e.target.value })} data-testid="campaign-headline" /></Field>
            <Field label="Body" hint="Blank line = new paragraph · lines starting with “- ” become bullets · **bold** · *italic*">
              <Textarea value={form.body} onChange={(e) => set({ body: e.target.value })} rows={10} data-testid="campaign-body" />
            </Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Button text"><Input value={form.button_text} onChange={(e) => set({ button_text: e.target.value })} data-testid="campaign-button-text" placeholder="Shop now" /></Field>
              <Field label="Button link"><Input value={form.button_url} onChange={(e) => set({ button_url: e.target.value })} data-testid="campaign-button-url" placeholder="https://eternalbiolabs.ca/shop" /></Field>
            </div>
            <Field label="Featured products" hint="Photo, price and a tracked Shop link for each (max 6).">
              <FeaturedPicker products={products} bundles={bundles} value={form.product_ids} onChange={(ids) => set({ product_ids: ids })} />
            </Field>
          </fieldset>

          {!locked && (
            <div className="border border-[#DDD7CF] rounded-lg p-4 bg-white" data-testid="campaign-schedule-box">
              <p className="text-xs tracking-[0.15em] uppercase text-[#6E675F] mb-2 flex items-center gap-2"><CalendarClock className="w-4 h-4" /> Schedule instead</p>
              <div className="flex items-center gap-2 flex-wrap">
                <Input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} data-testid="campaign-schedule-input" className="w-auto" />
                <Button variant="outline" size="sm" onClick={schedule} disabled={!!busy || !when} data-testid="campaign-schedule-button">
                  {busy === "schedule" ? <Loader2 className="w-4 h-4 mr-1 animate-spin" /> : <CalendarClock className="w-4 h-4 mr-1" />} Schedule
                </Button>
                <span className="text-[11px] text-[#9A9088]">Your local time · sends within 15 minutes of the chosen time.</span>
              </div>
            </div>
          )}
        </div>

        <div className="xl:sticky xl:top-6 self-start">
          <p className="text-xs tracking-[0.15em] uppercase text-[#6E675F] mb-2">Live preview</p>
          <iframe title="Email preview" srcDoc={preview} sandbox="" data-testid="campaign-preview" className="w-full h-[780px] border border-[#DDD7CF] rounded-lg bg-[#F7F5F2]" />
        </div>
      </div>

      <AlertDialog open={confirm} onOpenChange={setConfirm}>
        <AlertDialogContent data-testid="campaign-send-confirm">
          <AlertDialogHeader>
            <AlertDialogTitle>Send “{form.subject || form.name}” to {audience} subscriber{audience === 1 ? "" : "s"}?</AlertDialogTitle>
            <AlertDialogDescription>
              Audience: {SEGMENT_LABELS[form.segment]}. Emails go out one by one (about 100 a minute) with an unsubscribe link in every message; anyone who unsubscribes mid-send is skipped. This can't be undone once delivered.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel data-testid="campaign-send-cancel">Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={sendNow} data-testid="campaign-send-confirm-button" className="bg-[#1A1A1A] hover:bg-[#8C7B6B]">Send now</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
};
