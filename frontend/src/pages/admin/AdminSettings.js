import { useState, useEffect } from "react";
import { toast } from "sonner";
import api from "../../lib/api";
import { Input } from "../../components/ui/input";
import { Textarea } from "../../components/ui/textarea";
import { Label } from "../../components/ui/label";
import { Button } from "../../components/ui/button";

export const AdminSettings = () => {
  const [form, setForm] = useState({ etransfer_email: "", etransfer_name: "", instructions: "" });
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api.get("/settings")
      .then(({ data }) => setForm(data))
      .catch(() => toast.error("Failed to load settings"))
      .finally(() => setLoading(false));
  }, []);

  const save = async () => {
    if (!form.etransfer_email) {
      toast.error("E-Transfer email is required");
      return;
    }
    setSaving(true);
    try {
      await api.put("/admin/settings", form);
      toast.success("Settings saved — checkout page updated");
    } catch {
      toast.error("Failed to save settings");
    } finally {
      setSaving(false);
    }
  };

  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));

  if (loading) {
    return (
      <div className="flex justify-center py-20">
        <div className="w-8 h-8 border-2 border-[#8C7B6B] border-t-transparent rounded-full animate-spin" />
      </div>
    );
  }

  return (
    <div className="max-w-2xl border border-[#DDD7CF] rounded-lg bg-white p-8" data-testid="admin-settings-form">
      <h2 className="font-display text-lg uppercase tracking-wide text-[#1A1A1A] mb-2">E-Transfer Payment Settings</h2>
      <p className="text-sm text-[#6E675F] mb-8">These details are shown to customers on the checkout and order confirmation pages.</p>

      <div className="space-y-6">
        <div>
          <Label htmlFor="s-email">E-Transfer Email (where customers send money)</Label>
          <Input id="s-email" data-testid="settings-etransfer-email" value={form.etransfer_email} onChange={set("etransfer_email")} className="mt-1" />
        </div>
        <div>
          <Label htmlFor="s-name">Recipient Name</Label>
          <Input id="s-name" data-testid="settings-etransfer-name" value={form.etransfer_name} onChange={set("etransfer_name")} className="mt-1" />
        </div>
        <div>
          <Label htmlFor="s-instructions">Payment Instructions</Label>
          <Textarea id="s-instructions" data-testid="settings-instructions" value={form.instructions} onChange={set("instructions")} className="mt-1" rows={5} />
        </div>
        <Button data-testid="settings-save-button" onClick={save} disabled={saving} className="bg-[#8C7B6B] text-[#1A1A1A] hover:bg-[#75665A]">
          {saving ? "Saving…" : "Save Settings"}
        </Button>
      </div>
    </div>
  );
};
