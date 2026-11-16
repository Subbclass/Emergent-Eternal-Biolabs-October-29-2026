import { useState } from "react";
import { toast } from "sonner";
import { Sparkles, Loader2 } from "lucide-react";
import api from "../../lib/api";
import { Button } from "../../components/ui/button";
import { Textarea } from "../../components/ui/textarea";

// Describe the promo in a sentence → subject, preheader, headline, body and button text to edit.
export const CampaignAIDraft = ({ productIds, onDraft }) => {
  const [brief, setBrief] = useState("");
  const [busy, setBusy] = useState(false);

  const draft = async () => {
    setBusy(true);
    try {
      const { data } = await api.post("/admin/campaigns/draft", { brief, product_ids: productIds });
      onDraft(data);
      toast.success("Draft ready — review and edit before sending");
    } catch (e) {
      toast.error(e.response?.data?.detail || "Could not draft the email");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="border border-[#D4B36A] bg-[#FBF7EE] rounded-lg p-4" data-testid="campaign-ai-draft">
      <div className="flex items-center gap-2 mb-2">
        <Sparkles className="w-4 h-4 text-[#8A6D2F]" />
        <p className="text-xs tracking-[0.2em] uppercase font-semibold text-[#8A6D2F]">AI draft assistant</p>
      </div>
      <Textarea value={brief} onChange={(e) => setBrief(e.target.value)} rows={2} data-testid="campaign-ai-brief"
        placeholder="e.g. June restock — BPC-157 and TB-500 back in stock, 10% off this week with code JUNE10, research-only tone" className="bg-white" />
      <div className="flex items-center justify-between mt-2 gap-3">
        <p className="text-[11px] text-[#6E675F]">Writes in a research-only voice (no health claims). Featured products are included for context.</p>
        <Button type="button" size="sm" onClick={draft} disabled={busy || brief.trim().length < 3} data-testid="campaign-ai-draft-button" className="bg-[#8A6D2F] hover:bg-[#6F5724] shrink-0">
          {busy ? <Loader2 className="w-4 h-4 mr-1 animate-spin" /> : <Sparkles className="w-4 h-4 mr-1" />}
          {busy ? "Drafting…" : "Draft with AI"}
        </Button>
      </div>
    </div>
  );
};
