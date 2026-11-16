export const CAMPAIGN_STATUS = {
  draft: { label: "Draft", cls: "bg-[#EFEBE6] text-[#6E675F] border-[#DDD7CF]" },
  scheduled: { label: "Scheduled", cls: "bg-blue-50 text-blue-800 border-blue-300" },
  sending: { label: "Sending", cls: "bg-amber-50 text-amber-800 border-amber-300" },
  sent: { label: "Sent", cls: "bg-emerald-50 text-emerald-800 border-emerald-300" },
  cancelled: { label: "Cancelled", cls: "bg-red-50 text-red-800 border-red-300" },
  failed: { label: "Failed", cls: "bg-red-50 text-red-800 border-red-300" },
};

export const CampaignStatusBadge = ({ status }) => {
  const s = CAMPAIGN_STATUS[status] || CAMPAIGN_STATUS.draft;
  return (
    <span data-testid={`campaign-status-${status}`} className={`inline-flex items-center text-[10px] tracking-[0.12em] uppercase font-bold px-2 py-0.5 rounded-none border ${s.cls}`}>
      {s.label}
    </span>
  );
};

export const pct = (part, whole) => (whole ? `${Math.round((part / whole) * 100)}%` : "—");

export const fmtDate = (iso) => (iso ? new Date(iso).toLocaleString("en-CA", { dateStyle: "medium", timeStyle: "short" }) : "—");

export const SEGMENT_LABELS = {
  all: "Everyone on the list",
  customers: "Has ordered",
  never_ordered: "Never ordered",
  lapsed_60: "No order in 60+ days",
  signups: "Newsletter sign-ups",
};
