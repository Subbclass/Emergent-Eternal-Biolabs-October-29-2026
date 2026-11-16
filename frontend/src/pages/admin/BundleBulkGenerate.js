import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Sparkles, Loader2, Camera } from "lucide-react";
import api from "../../lib/api";
import { Button } from "../../components/ui/button";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "../../components/ui/alert-dialog";

const POLL_MS = 3000;

const COPY = {
  missing: {
    title: (n) => `Generate ${n} bundle image${n === 1 ? "" : "s"}?`,
    body: "Each bundle without a photo gets an AI hero image shot in the white studio from its vials' photos (about 20–30 seconds each, one after another — you can leave this page). Existing descriptions are kept; only blank ones are filled in.",
    action: "Generate",
  },
  all: {
    title: (n) => `Re-shoot all ${n} bundle${n === 1 ? "" : "s"} in the white studio?`,
    body: "Every bundle hero is regenerated from its vials' current product photos on the white reflective backdrop, replacing the existing image (about 20–30 seconds each, one after another — you can leave this page). Descriptions are kept; only blank ones are filled in.",
    action: "Re-shoot all",
  },
};

// One-click hero generation: bundles without an image, or a full re-shoot of every bundle; polls the job until it finishes.
export const BundleBulkGenerate = ({ bundles, onFinished }) => {
  const missing = bundles.filter((b) => !b.image_url).length;
  const [job, setJob] = useState(null);
  const [confirm, setConfirm] = useState(null);
  const timer = useRef(null);
  const mounted = useRef(true);

  const poll = useCallback(async () => {
    try {
      const { data } = await api.get("/admin/bundles/generate-missing");
      if (!mounted.current) return;
      setJob(data);
      if (data.running) timer.current = setTimeout(poll, POLL_MS);
      else if (data.total) {
        const ok = data.results.filter((r) => r.ok).length;
        const failed = data.results.filter((r) => !r.ok);
        if (failed.length) toast.warning(`${ok}/${data.total} bundle images generated. Failed: ${failed.map((r) => r.name).join(", ")}`);
        else toast.success(`${ok} bundle image${ok === 1 ? "" : "s"} generated.`);
        onFinished?.();
      }
    } catch {
      if (mounted.current) timer.current = setTimeout(poll, POLL_MS);
    }
  }, [onFinished]);

  useEffect(() => {
    mounted.current = true;
    api.get("/admin/bundles/generate-missing").then(({ data }) => {
      if (mounted.current && data.running) { setJob(data); timer.current = setTimeout(poll, POLL_MS); }
    }).catch(() => {});
    return () => { mounted.current = false; clearTimeout(timer.current); };
  }, [poll]);

  const start = async (scope) => {
    setConfirm(null);
    try {
      const { data } = await api.post(`/admin/bundles/generate-missing${scope === "all" ? "?all=true" : ""}`);
      setJob(data);
      if (data.running) timer.current = setTimeout(poll, POLL_MS);
      else toast.info(scope === "all" ? "There are no bundles to re-shoot." : "Every bundle already has an image.");
    } catch (e) {
      toast.error(e.response?.data?.detail || "Could not start bulk generation");
    }
  };

  const running = !!job?.running;
  if (bundles.length === 0 && !running) return null;
  const count = confirm === "all" ? bundles.length : missing;
  return (
    <>
      {running ? (
        <Button variant="outline" disabled data-testid="bulk-generate-kits-button" className="border-[#8C7B6B] text-[#1A1A1A]">
          <Loader2 className="w-4 h-4 mr-2 animate-spin" />
          <span data-testid="bulk-generate-progress">{job.scope === "all" ? "Re-shooting" : "Generating"} {job.done} / {job.total}…</span>
        </Button>
      ) : (
        <>
          {missing > 0 && (
            <Button variant="outline" onClick={() => setConfirm("missing")} data-testid="bulk-generate-kits-button" className="border-[#8C7B6B] text-[#1A1A1A] hover:bg-[#F3EFE9]">
              <Sparkles className="w-4 h-4 mr-2 text-[#8C7B6B]" />
              Generate kits for {missing} bundle{missing === 1 ? "" : "s"} without an image
            </Button>
          )}
          <Button variant="outline" onClick={() => setConfirm("all")} data-testid="bulk-reshoot-all-button" className="border-[#DDD7CF] text-[#1A1A1A] hover:bg-[#F3EFE9]">
            <Camera className="w-4 h-4 mr-2 text-[#8C7B6B]" />
            Re-shoot all {bundles.length} in white studio
          </Button>
        </>
      )}

      <AlertDialog open={!!confirm} onOpenChange={(o) => !o && setConfirm(null)}>
        <AlertDialogContent data-testid="bulk-generate-confirm">
          <AlertDialogHeader>
            <AlertDialogTitle>{confirm && COPY[confirm].title(count)}</AlertDialogTitle>
            <AlertDialogDescription>{confirm && COPY[confirm].body} You can replace any result afterwards by editing the bundle.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel data-testid="bulk-generate-cancel">Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={() => start(confirm)} data-testid="bulk-generate-start" className="bg-[#1A1A1A] hover:bg-[#8C7B6B]">
              {confirm && COPY[confirm].action}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
};
