import { useState } from "react";
import { toast } from "sonner";
import { Sparkles, Loader2 } from "lucide-react";
import api from "../../lib/api";
import { Button } from "../../components/ui/button";

// Renders the white-studio product photo (same master scene as every other product) from the form's name + dosage.
export const StudioRenderButton = ({ name, dosage, hasImage, onRendered }) => {
  const [busy, setBusy] = useState(false);
  const ready = !!name.trim();

  const render = async () => {
    setBusy(true);
    try {
      const { data } = await api.post("/admin/products/studio-render", { name: name.trim(), dosage: dosage.trim() });
      onRendered(data.image_url);
      toast.success("Studio render ready");
    } catch (e) {
      toast.error(e.response?.data?.detail || "Could not generate the studio render");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-2">
      <Button type="button" variant="outline" size="sm" onClick={render} disabled={!ready || busy} data-testid="product-form-studio-render-button" className="border-[#8C7B6B] text-[#1A1A1A] hover:bg-[#F3EFE9]">
        {busy ? <Loader2 className="w-4 h-4 mr-1 animate-spin" /> : <Sparkles className="w-4 h-4 mr-1 text-[#8C7B6B]" />}
        {busy ? "Rendering…" : hasImage ? "Re-render studio photo" : "Generate studio render"}
      </Button>
      <p className="text-xs text-[#6E675F] mt-1.5" data-testid="product-form-studio-render-hint">
        {ready
          ? `White-studio vial with a "${name.trim()}${dosage.trim() ? ` ${dosage.trim()}` : ""}" label. Leave the image empty and it is generated automatically when you save.`
          : "Enter a name (and dosage) to render the matching white-studio photo — or leave the image empty to generate it on save."}
      </p>
    </div>
  );
};
