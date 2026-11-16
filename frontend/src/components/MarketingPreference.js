import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Mail } from "lucide-react";
import api from "../lib/api";
import { Switch } from "./ui/switch";

// Account page toggle for marketing emails; the owner of the address may opt out or back in at any time.
export const MarketingPreference = () => {
  const [subscribed, setSubscribed] = useState(null);
  useEffect(() => { api.get("/me/marketing").then(({ data }) => setSubscribed(data.subscribed)).catch(() => {}); }, []);
  if (subscribed === null) return null;
  const toggle = async (next) => {
    setSubscribed(next);
    try {
      await api.put("/me/marketing", { subscribed: next });
      toast.success(next ? "You'll receive our research notes and offers" : "You won't receive marketing emails");
    } catch {
      setSubscribed(!next);
      toast.error("Could not update your preference");
    }
  };
  return (
    <div className="flex items-center justify-between gap-4 border border-[#DDD7CF] bg-white rounded-lg px-5 py-4 mb-10" data-testid="marketing-preference">
      <div className="flex items-start gap-3">
        <Mail className="w-5 h-5 text-[#8C7B6B] mt-0.5 shrink-0" />
        <div>
          <p className="text-sm font-medium text-[#1A1A1A]">Research notes &amp; offers by email</p>
          <p className="text-xs text-[#6E675F] mt-0.5">A few emails a month about new batches and lab results. Order and shipping emails are always sent.</p>
        </div>
      </div>
      <Switch checked={subscribed} onCheckedChange={toggle} data-testid="marketing-preference-switch" />
    </div>
  );
};
