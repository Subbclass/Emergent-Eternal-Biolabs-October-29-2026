const STYLES = {
  pending: "bg-[#F2EBD9] text-[#8A6D1A] border-[#D4AF37]",
  verified: "bg-emerald-50 text-emerald-800 border-emerald-300",
  shipped: "bg-blue-50 text-blue-800 border-blue-300",
  completed: "bg-[#F5F5F0] text-[#1A1A1A] border-[#E0E0D8]",
  cancelled: "bg-red-50 text-red-800 border-red-300",
};

const LABELS = {
  pending: "Pending Payment",
  verified: "Payment Verified",
  shipped: "Shipped",
  completed: "Completed",
  cancelled: "Cancelled",
};

export const StatusBadge = ({ status }) => (
  <span
    data-testid={`status-badge-${status}`}
    className={`inline-flex items-center text-xs tracking-[0.1em] uppercase font-semibold px-3 py-1 rounded-full border ${STYLES[status] || STYLES.pending}`}
  >
    {LABELS[status] || status}
  </span>
);
