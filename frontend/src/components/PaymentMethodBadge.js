import { Mail, CreditCard, Coins } from "lucide-react";

export const PAYMENT_METHOD_LABELS = { etransfer: "e-Transfer", card: "Debit Card", credit: "Credit Card", crypto: "Crypto" };

// Legacy Stripe orders carry payment_method "card" with a stripe_session_id → credit card.
export const paymentMethodKey = (order) =>
  order?.payment_method === "card" && order?.stripe_session_id ? "credit" : order?.payment_method || "etransfer";

const STYLES = {
  etransfer: "bg-[#EAE5DE] text-[#6B5D50] border-[#D4C9BC]",
  card: "bg-[#E8F0FE] text-[#1E4E9A] border-[#B9CDF0]",
  credit: "bg-[#F3E8FF] text-[#6B21A8] border-[#D8B4FE]",
  crypto: "bg-[#E6F4EA] text-[#2D6A4F] border-[#B7DFC3]",
};
const ICONS = { etransfer: Mail, card: CreditCard, credit: CreditCard, crypto: Coins };

export const PaymentMethodBadge = ({ order, testid }) => {
  const key = paymentMethodKey(order);
  const Icon = ICONS[key] || Mail;
  return (
    <span
      className={`inline-flex items-center gap-1 text-[10px] font-bold tracking-wide uppercase border rounded px-1.5 py-0.5 whitespace-nowrap ${STYLES[key] || STYLES.etransfer}`}
      data-testid={testid}
    >
      <Icon className="w-3 h-3" /> {PAYMENT_METHOD_LABELS[key] || key}
    </span>
  );
};
