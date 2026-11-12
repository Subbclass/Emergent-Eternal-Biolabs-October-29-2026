import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Sparkles, Loader2 } from "lucide-react";
import api from "../../lib/api";
import { Button } from "../../components/ui/button";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "../../components/ui/alert-dialog";

const POLL_MS = 3000;

// One-click hero generation for every bundle that has no image; polls the job until it finishes.
export const BundleBulkGenerate = ({ bundles, onFinished }) => {
  const missing = bundles.filter((b) => !b.image_url).length;
  const [job, setJob] = useState(null);
  const [confirm, setConfirm] = useState(false);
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

  const start = async () => {
    setConfirm(false);
    try {
      const { data } = await api.post("/admin/bundles/generate-missing");
      setJob(data);
      if (data.running) timer.current = setTimeout(poll, POLL_MS);
      else toast.info("Every bundle already has an image.");
    } catch (e) {
      toast.error(e.response?.data?.detail || "Could not start bulk generation");
    }
  };

  const running = !!job?.running;
  if (missing === 0 && !running) return null;
  return (
    <>
      <Button
        variant="outline"
        onClick={() => setConfirm(true)}
        disabled={running}
        data-testid="bulk-generate-kits-button"
        className="border-[#8C7B6B] text-[#1A1A1A] hover:bg-[#F3EFE9]"
      >
        {running ? <Loader2 className="w-4 h-4 mr-2 animate-spin" /> : <Sparkles className="w-4 h-4 mr-2 text-[#8C7B6B]" />}
        {running
          ? <span data-testid="bulk-generate-progress">Generating {job.done} / {job.total}…</span>
          : `Generate kits for ${missing} bundle${missing === 1 ? "" : "s"} without an image`}
      </Button>

      <AlertDialog open={confirm} onOpenChange={setConfirm}>
        <AlertDialogContent data-testid="bulk-generate-confirm">
          <AlertDialogHeader>
            <AlertDialogTitle>Generate {missing} bundle image{missing === 1 ? "" : "s"}?</AlertDialogTitle>
            <AlertDialogDescription>
              Each bundle without a photo gets an AI hero image composed from its vials' photos (about 20–30 seconds each, one after another — you can leave this page).
              Existing descriptions are kept; only blank ones are filled in. You can replace any result afterwards by editing the bundle.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel data-testid="bulk-generate-cancel">Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={start} data-testid="bulk-generate-start" className="bg-[#1A1A1A] hover:bg-[#8C7B6B]">
              Generate
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
};
