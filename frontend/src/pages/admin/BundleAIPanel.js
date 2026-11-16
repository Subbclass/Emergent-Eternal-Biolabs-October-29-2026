import { useState } from "react";
import { toast } from "sonner";
import { Sparkles, Loader2 } from "lucide-react";
import api from "../../lib/api";
import { Button } from "../../components/ui/button";

export const BundleAIPanel = ({ form, setForm }) => {
  const [busy, setBusy] = useState(false);
  const comps = form.components.filter((c) => c.product_id);
  const ready = form.name.trim() && comps.length > 0;
  const hasOutput = !!(form.image_url || form.description.trim());

  const generate = async () => {
    setBusy(true);
    try {
      const { data } = await api.post("/admin/bundles/generate", {
        name: form.name.trim(),
        components: comps.map((c) => ({ product_id: c.product_id, quantity: Math.max(1, +c.quantity || 1) })),
      });
      setForm((f) => ({
        ...f,
        ...(data.image_url ? { image_url: data.image_url } : {}),
        ...(data.description ? { description: data.description } : {}),
      }));
      if (data.errors?.image) toast.warning("Description ready, but the image couldn't be generated. Try Regenerate.");
      else if (data.errors?.description) toast.warning("Image ready, but the description couldn't be generated. Try Regenerate.");
      else toast.success("AI Stack Kit ready. Review it, then save the bundle.");
    } catch (e) {
      toast.error(e.response?.data?.detail || "AI Stack Kit failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="border border-[#8C7B6B]/40 rounded-lg p-4 bg-[#F3EFE9]" data-testid="bundle-ai-panel">
      <div className="flex items-center gap-2">
        <Sparkles className="w-4 h-4 text-[#8C7B6B]" />
        <span className="text-[11px] uppercase tracking-[0.14em] font-bold text-[#1A1A1A]">AI Stack Kit</span>
      </div>
      <p className="text-xs text-[#6E675F] mt-1.5">
        Creates a white-studio hero image from the selected vials' photos and a short "why this stack works" description. Review both before saving — you can still edit or re-upload.
      </p>
      <Button
        type="button"
        onClick={generate}
        disabled={!ready || busy}
        data-testid="bundle-ai-generate-button"
        className="mt-3 w-full bg-[#1A1A1A] hover:bg-[#8C7B6B] text-white"
      >
        {busy ? <Loader2 className="w-4 h-4 mr-2 animate-spin" /> : <Sparkles className="w-4 h-4 mr-2" />}
        {busy ? "Generating…" : hasOutput ? "Regenerate" : "Generate"}
      </Button>
      {busy && (
        <p className="text-xs text-[#6E675F] mt-2 text-center" data-testid="bundle-ai-hint">This takes about 20–40 seconds.</p>
      )}
      {!ready && !busy && (
        <p className="text-xs text-[#9A9288] mt-2 text-center" data-testid="bundle-ai-prereq">Add a name and at least 1 product first.</p>
      )}
    </div>
  );
};
