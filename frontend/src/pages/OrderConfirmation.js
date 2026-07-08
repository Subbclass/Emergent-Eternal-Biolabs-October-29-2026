import { useState, useEffect } from "react";
import { useParams, Link } from "react-router-dom";
import { CheckCircle2, Mail, Clock, Truck, MapPin } from "lucide-react";
import api from "../lib/api";
import { useAuth } from "../context/AuthContext";
import { StatusBadge } from "../components/StatusBadge";
import { EtransferSteps } from "../components/EtransferSteps";

export default function OrderConfirmation() {
  const { id } = useParams();
  const { user, loading: authLoading, login } = useAuth();
  const [order, setOrder] = useState(null);
  const [settings, setSettings] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!user) return;
    Promise.all([api.get(`/orders/${id}`), api.get("/settings")])
      .then(([o, s]) => { setOrder(o.data); setSettings(s.data); })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [id, user]);

  if (authLoading || (user && loading)) {
    return (
      <div className="relative z-10 flex justify-center py-40">
        <div className="w-8 h-8 border-2 border-[#8C7B6B] border-t-transparent rounded-full animate-spin" />
      </div>
    );
  }
  if (!user) {
    return (
      <div className="relative z-10 max-w-md mx-auto px-6 py-32 text-center">
        <h1 className="font-display text-xl sm:text-2xl uppercase tracking-wide text-[#1A1A1A]">Sign in to view your order</h1>
        <p className="text-sm text-[#6E675F] mt-3">Use the Google account you placed the order with.</p>
        <button data-testid="order-signin-button" onClick={login} className="mt-8 bg-[#8C7B6B] text-white text-xs tracking-[0.15em] uppercase font-semibold px-10 py-4 rounded-full hover:bg-[#75665A] transition-colors">
          Sign In with Google
        </button>
      </div>
    );
  }
  if (!order) {
    return <p className="relative z-10 text-center text-[#6E675F] py-40">Order not found.</p>;
  }

  return (
    <div className="relative z-10 max-w-3xl mx-auto px-6 lg:px-8 py-16">
      <div className="text-center mb-12">
        <CheckCircle2 className="w-14 h-14 text-[#8C7B6B] mx-auto mb-5" />
        <h1 className="font-display text-lg uppercase tracking-wide sm:text-3xl uppercase tracking-wide text-[#1A1A1A]" data-testid="order-confirmation-heading">
          Order Placed
        </h1>
        <p className="text-base text-[#6E675F] mt-3">
          Order <strong className="text-[#1A1A1A]" data-testid="order-number">{order.order_number}</strong>
        </p>
        <div className="mt-4 flex justify-center"><StatusBadge status={order.status} /></div>
      </div>

      {order.status === "pending" && (
        <div className="border-2 border-[#8C7B6B] rounded-lg p-8 bg-white mb-10" data-testid="confirmation-etransfer-instructions">
          <div className="flex items-center gap-3 mb-6">
            <Mail className="w-6 h-6 text-[#8C7B6B]" />
            <h2 className="font-display text-lg uppercase tracking-wide text-[#1A1A1A]">Complete Your Payment</h2>
          </div>
          <EtransferSteps
            testidPrefix="confirmation"
            steps={settings?.etransfer_steps || []}
            values={{
              AMOUNT: { text: `$${order.total.toFixed(2)} CAD`, testid: "confirmation-amount", className: "text-[#8C7B6B] text-xl" },
              ETRANSFER_EMAIL: { text: settings?.etransfer_email || "…", testid: "confirmation-etransfer-email" },
              RECIPIENT_NAME: { text: settings?.etransfer_name || "" },
              YOUR_EMAIL: { text: order.email },
              ORDER_NUMBER: { text: order.order_number, testid: "confirmation-order-number" },
            }}
          />
          {settings?.instructions && (
            <p className="text-sm text-[#6E675F] mt-6 pt-6 border-t border-[#DDD7CF]">{settings.instructions}</p>
          )}
          <div className="flex items-center gap-2 mt-6 text-sm text-[#6E675F]">
            <Clock className="w-4 h-4 text-[#8C7B6B]" />
            Your order will be verified once payment is received.
          </div>
        </div>
      )}

      {order.shipping_address && (
        <div className="border border-[#DDD7CF] rounded-lg p-6 bg-white mb-10" data-testid="order-shipping-address">
          <p className="text-xs tracking-[0.2em] uppercase font-semibold text-[#6E675F] flex items-center gap-2">
            <MapPin className="w-4 h-4" /> Shipping To
          </p>
          <div className="text-base text-[#1A1A1A] mt-3 leading-relaxed">
            <p data-testid="shipping-address-name">{order.shipping_address.name}</p>
            <p>{order.shipping_address.line1}{order.shipping_address.line2 ? `, ${order.shipping_address.line2}` : ""}</p>
            <p>{order.shipping_address.city}, {order.shipping_address.province} {order.shipping_address.postal_code}</p>
            {order.shipping_address.phone && <p className="text-sm text-[#6E675F] mt-1">Phone: {order.shipping_address.phone}</p>}
          </div>
        </div>
      )}

      {order.tracking_number && (
        <div className="border border-[#DDD7CF] rounded-lg p-6 bg-white mb-10 flex items-center gap-4" data-testid="order-tracking-box">
          <Truck className="w-6 h-6 text-[#8C7B6B] shrink-0" />
          <div>
            <p className="text-xs tracking-[0.2em] uppercase font-semibold text-[#6E675F]">Tracking Number</p>
            <p className="text-lg font-medium text-[#1A1A1A] mt-1" data-testid="order-tracking-number">{order.tracking_number}</p>
          </div>
        </div>
      )}

      <div className="border border-[#DDD7CF] rounded-lg p-6 bg-white">
        <p className="text-xs tracking-[0.2em] uppercase font-semibold text-[#6E675F] mb-5">Items</p>
        {order.items.map((i) => (
          <div key={i.product_id} className="flex justify-between text-sm py-2">
            <span className="text-[#1A1A1A]">{i.name} {i.dosage} × {i.quantity}</span>
            <span className="text-[#6E675F]">${(i.price * i.quantity).toFixed(2)}</span>
          </div>
        ))}
        <div className="border-t border-[#DDD7CF] mt-4 pt-4 space-y-2">
          {(order.discount_amount > 0 || order.rewards_discount > 0 || (order.coupon_discount || 0) > 0) && (
            <div className="flex justify-between text-sm">
              <span className="text-[#6E675F]">Subtotal</span>
              <span className="text-[#1A1A1A]">${(order.subtotal || order.total).toFixed(2)}</span>
            </div>
          )}
          {order.discount_amount > 0 && (
            <div className="flex justify-between text-sm">
              <span className="text-[#2D6A4F] font-medium">Bulk discounts</span>
              <span className="text-[#2D6A4F] font-medium">−${order.discount_amount.toFixed(2)}</span>
            </div>
          )}
          {(order.coupon_discount || 0) > 0 && (
            <div className="flex justify-between text-sm" data-testid="confirmation-coupon-row">
              <span className="text-[#2D6A4F] font-medium">Coupon ({order.coupon_code})</span>
              <span className="text-[#2D6A4F] font-medium" data-testid="confirmation-coupon-amount">−${order.coupon_discount.toFixed(2)}</span>
            </div>
          )}
          {(order.rewards_discount || 0) > 0 && (
            <div className="flex justify-between text-sm" data-testid="confirmation-rewards-row">
              <span className="text-[#8A6D2F] font-medium">Rewards ({order.rewards_points_used} points)</span>
              <span className="text-[#8A6D2F] font-medium" data-testid="confirmation-rewards-amount">−${order.rewards_discount.toFixed(2)}</span>
            </div>
          )}
          <div className="flex justify-between text-sm" data-testid="confirmation-shipping-row">
            <span className="text-[#6E675F]">Shipping</span>
            {(order.shipping_fee || 0) > 0 ? (
              <span className="text-[#1A1A1A]" data-testid="confirmation-shipping-amount">${order.shipping_fee.toFixed(2)}</span>
            ) : (
              <span className="text-[#2D6A4F] font-medium" data-testid="confirmation-shipping-amount">FREE</span>
            )}
          </div>
          <div className="flex justify-between items-center">
            <span className="text-sm font-semibold text-[#1A1A1A]">Total</span>
            <span className="text-xl font-medium text-[#1A1A1A]">${order.total.toFixed(2)} CAD</span>
          </div>
        </div>
      </div>

      <div className="text-center mt-10">
        <Link to="/my-orders" data-testid="view-my-orders-link" className="text-xs tracking-[0.2em] uppercase font-semibold text-[#8C7B6B] hover:text-[#75665A]">
          View My Orders →
        </Link>
      </div>
    </div>
  );
}
