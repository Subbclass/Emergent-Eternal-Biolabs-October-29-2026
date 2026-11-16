import { useEffect, useState } from "react";
import { toast } from "sonner";
import api from "../../lib/api";
import { Input } from "../../components/ui/input";
import { Label } from "../../components/ui/label";
import { Button } from "../../components/ui/button";

// Sender identity shown in every campaign footer (CASL requires the business name + mailing address).
export const CampaignSettings = () => {
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.get("/admin/campaign-settings").then(({ data }) => setForm(data)).catch(() => {}); }, []);
  if (!form) return null;
  const save = async () => {
    setBusy(true);
    try {
      const { data } = await api.put("/admin/campaign-settings", form);
      setForm(data);
      toast.success("Campaign settings saved");
    } catch (e) {
      toast.error(e.response?.data?.detail || "Could not save");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="max-w-xl space-y-4" data-testid="campaign-settings">
      <div>
        <Label>From name</Label>
        <Input value={form.from_name} onChange={(e) => setForm({ ...form, from_name: e.target.value })} data-testid="campaign-settings-from-name" />
        <p className="text-[11px] text-[#9A9088] mt-1">Emails are sent from your verified sender address with this display name.</p>
      </div>
      <div>
        <Label>Reply-to (optional)</Label>
        <Input value={form.reply_to} onChange={(e) => setForm({ ...form, reply_to: e.target.value })} placeholder="support@eternalbiolabs.ca" data-testid="campaign-settings-reply-to" />
      </div>
      <div>
        <Label>Mailing address (footer)</Label>
        <Input value={form.mailing_address} onChange={(e) => setForm({ ...form, mailing_address: e.target.value })} data-testid="campaign-settings-address" />
        <p className="text-[11px] text-[#9A9088] mt-1">Canada's anti-spam law requires your business name and a mailing address in every marketing email. Shown in the footer with the unsubscribe link.</p>
      </div>
      <Button onClick={save} disabled={busy} data-testid="campaign-settings-save" className="bg-[#8C7B6B] hover:bg-[#75665A]">Save settings</Button>
    </div>
  );
};
