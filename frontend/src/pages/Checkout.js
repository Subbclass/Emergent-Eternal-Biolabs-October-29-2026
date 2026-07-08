import { useState, useEffect, useRef } from "react";
import { useNavigate } from "react-router-dom";
import { Mail, ShieldCheck, ArrowRight, Gift, Ticket, X } from "lucide-react";
import { Turnstile } from "@marsidev/react-turnstile";
import { toast } from "sonner";
import api from "../lib/api";
import { useAuth } from "../context/AuthContext";
import { useCart } from "../context/CartContext";
import { Seo } from "../components/Seo";
import { EtransferSteps } from "../components/EtransferSteps";
import { ShippingAddressForm, validateShippingAddress, EMPTY_ADDRESS } from "../components/ShippingAddressForm";

const TURNSTILE_SITE_KEY = process.env.REACT_APP_TURNSTILE_SITE_KEY;
const TURNSTILE_OPTIONS = { theme: "light" };

const loadSavedAddress = () => {
  try {
    return { ...EMPTY_ADDRESS, ...JSON.parse(localStorage.getItem("shipping_address") || "{}") };
  } catch {
    return { ...EMPTY_ADDRESS };
  }
};

export default function Checkout() {
  const { user, loading: authLoading, login } = useAuth();
  const { items, subtotal, discountAmount, merchTotal, shipping, total, clearCart } = useCart();
  const [settings, setSettings] = useState(null);
  const [placing, setPlacing] = useState(false);
  const [captchaToken, setCaptchaToken] = useState(null);
  const [honeypot, setHoneypot] = useState("");
  const [address, setAddress] = useState(loadSavedAddress);
  const [redeem, setRedeem] = useState(false);
  const [couponInput, setCouponInput] = useState("");
  const [coupon, setCoupon] = useState(null);
  const [applyingCoupon, setApplyingCoupon] = useState(false);
  const mountedAt = useRef(Date.now());
  const navigate = useNavigate();

  useEffect(() => {
    api.get("/settings").then(({ data }) => setSettings(data)).catch(() => {});
  }, []);

  useEffect(() => {
    if (user?.name) setAddress((a) => (a.name ? a : { ...a, name: user.name }));
  }, [user]);

  const couponDiscount = coupon
    ? +(coupon.discount_type === "percent"
        ? (merchTotal * coupon.discount_value) / 100
        : Math.min(coupon.discount_value, merchTotal)).toFixed(2)
    : 0;
  const afterCoupon = +(merchTotal - couponDiscount).toFixed(2);
  const redeemRate = settings?.rewards_redeem_rate || 100;
  const rewardsAvailable = !!settings?.rewards_enabled && (user?.points || 0) > 0;
  const rewardsValue = rewardsAvailable ? +Math.min(user.points / redeemRate, afterCoupon).toFixed(2) : 0;
  const rewardsApplied = redeem && rewardsValue > 0 ? rewardsValue : 0;
  const payTotal = +(total - couponDiscount - rewardsApplied).toFixed(2);

  const applyCoupon = async () => {
    const code = couponInput.trim();
    if (!code) return;
    setApplyingCoupon(true);
    try {
      const { data } = await api.post("/coupons/validate", { code });
      setCoupon(data);
      setCouponInput("");
      toast.success(`Coupon ${data.code} applied`);
    } catch (e) {
      toast.error(e.response?.data?.detail || "Invalid coupon code");
    } finally {
      setApplyingCoupon(false);
    }
  };

  const placeOrder = async () => {
    const addressError = validateShippingAddress(address);
    if (addressError) {
      toast.error(addressError);
      return;
    }
    if (TURNSTILE_SITE_KEY && !captchaToken) {
      toast.error("Please complete the human verification.");
      return;
    }
    setPlacing(true);
    try {
      const shippingAddress = { ...address, postal_code: address.postal_code.trim().toUpperCase() };
      const { data } = await api.post("/orders", {
        items: items.map((i) => ({ product_id: i.product_id, quantity: i.quantity })),
        shipping_address: shippingAddress,
        redeem_points: redeem,
        coupon_code: coupon?.code || null,
        turnstile_token: captchaToken,
        elapsed_ms: Date.now() - mountedAt.current,
        company: honeypot,
      });
      localStorage.setItem("shipping_address", JSON.stringify(shippingAddress));
      clearCart();
      navigate(`/order/${data.id}`);
    } catch (e) {
      toast.error(e.response?.data?.detail || "Failed to place order");
    } finally {
      setPlacing(false);
    }
  };

  if (authLoading) {
    return (
      <div className="relative z-10 flex justify-center py-40">
        <div className="w-8 h-8 border-2 border-[#8C7B6B] border-t-transparent rounded-full animate-spin" />
      </div>
    );
  }

  if (!user) {
    return (
      <div className="relative z-10 max-w-md mx-auto px-6 py-32 text-center">
        <ShieldCheck className="w-12 h-12 text-[#8C7B6B] mx-auto mb-6" />
        <h1 className="font-display text-xl sm:text-2xl uppercase tracking-wide text-[#1A1A1A]">Sign in to checkout</h1>
        <p className="text-base text-[#6E675F] mt-4">
          Your account email is used to verify your e-Transfer payment, so we need to know who you are.
        </p>
        <button
          data-testid="checkout-signin-button"
          onClick={login}
          className="mt-8 bg-[#8C7B6B] text-[#1A1A1A] text-xs tracking-[0.15em] uppercase font-semibold px-10 py-4 rounded-full hover:bg-[#75665A] transition-colors"
        >
          Sign In with Google
        </button>
      </div>
    );
  }

  if (items.length === 0) {
    return (
      <div className="relative z-10 max-w-md mx-auto px-6 py-32 text-center">
        <h1 className="font-display text-xl sm:text-2xl uppercase tracking-wide text-[#1A1A1A]">Your cart is empty</h1>
        <button data-testid="checkout-back-to-shop" onClick={() => navigate("/")} className="mt-8 text-xs tracking-[0.2em] uppercase font-semibold text-[#8C7B6B]">
          Back to shop
        </button>
      </div>
    );
  }

  return (
    <div className="relative z-10 max-w-5xl mx-auto px-6 lg:px-8 py-16">
      <Seo title="Checkout" path="/checkout" noindex />
      <h1 className="font-display text-lg uppercase tracking-wide sm:text-3xl uppercase tracking-wide text-[#1A1A1A] mb-12">Checkout</h1>

      <div className="grid grid-cols-1 lg:grid-cols-5 gap-12">
        <div className="lg:col-span-3">
          <ShippingAddressForm address={address} onChange={setAddress} />
          <div className="border-2 border-[#8C7B6B] rounded-lg p-8 bg-white" data-testid="checkout-etransfer-instructions">
            <div className="flex items-center gap-3 mb-6">
              <Mail className="w-6 h-6 text-[#8C7B6B]" />
              <h2 className="font-display text-lg sm:text-xl uppercase tracking-wide text-[#1A1A1A]">Payment by Interac e-Transfer</h2>
            </div>
            <EtransferSteps
              testidPrefix="checkout"
              steps={settings?.etransfer_steps || []}
              values={{
                AMOUNT: { text: `$${payTotal.toFixed(2)} CAD`, testid: "checkout-amount", className: "text-[#8C7B6B]" },
                ETRANSFER_EMAIL: { text: settings?.etransfer_email || "…", testid: "checkout-etransfer-email" },
                RECIPIENT_NAME: { text: settings?.etransfer_name || "", testid: "checkout-etransfer-name" },
                YOUR_EMAIL: { text: user.email, testid: "checkout-user-email" },
                ORDER_NUMBER: { text: "(shown after you place the order)", plain: true },
              }}
            />
            {settings?.instructions && (
              <p className="text-sm text-[#6E675F] mt-6 pt-6 border-t border-[#DDD7CF]" data-testid="checkout-custom-instructions">
                {settings.instructions}
              </p>
            )}
          </div>
        </div>

        <div className="lg:col-span-2">
          <div className="border border-[#DDD7CF] rounded-lg p-6 bg-white">
            <p className="text-xs tracking-[0.2em] uppercase font-semibold text-[#6E675F] mb-5">Order Summary</p>
            <div className="space-y-3">
              {items.map((i) => (
                <div key={i.product_id} className="flex justify-between text-sm">
                  <span className="text-[#1A1A1A]" data-testid={`checkout-summary-item-${i.product_id}`}>
                    {i.name}{i.dosage ? ` ${i.dosage}` : ""} × {i.quantity}
                  </span>
                  <span className="text-[#6E675F]">${(i.price * i.quantity).toFixed(2)}</span>
                </div>
              ))}
            </div>

            <div className="mt-5" data-testid="coupon-box">
              {coupon ? (
                <div className="flex items-center justify-between bg-[#EAF2EC] border border-[#2D6A4F]/30 rounded-lg px-4 py-3">
                  <span className="text-sm text-[#1A1A1A] flex items-center gap-2 min-w-0">
                    <Ticket className="w-4 h-4 text-[#2D6A4F] shrink-0" />
                    <strong data-testid="applied-coupon-code">{coupon.code}</strong>
                    <span className="text-[#2D6A4F] truncate">
                      ({coupon.discount_type === "percent" ? `${coupon.discount_value}% off` : `$${coupon.discount_value.toFixed(2)} off`})
                    </span>
                  </span>
                  <button data-testid="remove-coupon-button" onClick={() => setCoupon(null)} className="text-[#6E675F] hover:text-[#1A1A1A] shrink-0" aria-label="Remove coupon">
                    <X className="w-4 h-4" />
                  </button>
                </div>
              ) : (
                <div className="flex gap-2">
                  <input
                    data-testid="coupon-code-input"
                    value={couponInput}
                    onChange={(e) => setCouponInput(e.target.value.toUpperCase())}
                    onKeyDown={(e) => e.key === "Enter" && applyCoupon()}
                    placeholder="Coupon code"
                    className="flex-1 min-w-0 border border-[#DDD7CF] rounded-lg px-4 py-2.5 text-sm uppercase tracking-wide focus:outline-none focus:border-[#8C7B6B] bg-white"
                  />
                  <button
                    data-testid="apply-coupon-button"
                    onClick={applyCoupon}
                    disabled={applyingCoupon || !couponInput.trim()}
                    className="text-xs tracking-[0.15em] uppercase font-semibold text-[#8C7B6B] border border-[#8C7B6B] rounded-lg px-4 hover:bg-[#8C7B6B] hover:text-white transition-colors disabled:opacity-50"
                  >
                    {applyingCoupon ? "…" : "Apply"}
                  </button>
                </div>
              )}
            </div>

            {rewardsAvailable && rewardsValue > 0 && (
              <label className="mt-5 flex items-start gap-3 bg-[#F6F1E7] border border-[#D4B36A]/50 rounded-lg px-4 py-3 cursor-pointer" data-testid="rewards-redeem-box">
                <input
                  type="checkbox"
                  checked={redeem}
                  onChange={(e) => setRedeem(e.target.checked)}
                  data-testid="redeem-points-checkbox"
                  className="mt-0.5 accent-[#8C7B6B]"
                />
                <span className="text-sm text-[#1A1A1A]">
                  <Gift className="w-3.5 h-3.5 inline mr-1 text-[#8C7B6B]" />
                  Apply my <strong>{user.points}</strong> reward points — save <strong>${rewardsValue.toFixed(2)}</strong>
                </span>
              </label>
            )}

            <div className="border-t border-[#DDD7CF] mt-5 pt-5 space-y-2">
              <div className="flex justify-between text-sm">
                <span className="text-[#6E675F]">Subtotal</span>
                <span className="text-[#1A1A1A]" data-testid="checkout-subtotal">${subtotal.toFixed(2)}</span>
              </div>
              {discountAmount > 0 && (
                <div className="flex justify-between text-sm" data-testid="checkout-discount-row">
                  <span className="text-[#2D6A4F] font-medium">Bulk discounts</span>
                  <span className="text-[#2D6A4F] font-medium" data-testid="checkout-discount-amount">−${discountAmount.toFixed(2)}</span>
                </div>
              )}
              {couponDiscount > 0 && (
                <div className="flex justify-between text-sm" data-testid="checkout-coupon-row">
                  <span className="text-[#2D6A4F] font-medium">Coupon ({coupon.code})</span>
                  <span className="text-[#2D6A4F] font-medium" data-testid="checkout-coupon-amount">−${couponDiscount.toFixed(2)}</span>
                </div>
              )}
              {rewardsApplied > 0 && (
                <div className="flex justify-between text-sm" data-testid="checkout-rewards-row">
                  <span className="text-[#8A6D2F] font-medium">Rewards</span>
                  <span className="text-[#8A6D2F] font-medium" data-testid="checkout-rewards-amount">−${rewardsApplied.toFixed(2)}</span>
                </div>
              )}
              <div className="flex justify-between text-sm" data-testid="checkout-shipping-row">
                <span className="text-[#6E675F]">Shipping</span>
                {shipping > 0 ? (
                  <span className="text-[#1A1A1A]" data-testid="checkout-shipping-amount">${shipping.toFixed(2)}</span>
                ) : (
                  <span className="text-[#2D6A4F] font-medium" data-testid="checkout-shipping-amount">FREE</span>
                )}
              </div>
              <div className="flex justify-between items-center pt-2 border-t border-[#DDD7CF]">
                <span className="text-sm font-semibold text-[#1A1A1A]">Total</span>
                <span className="text-2xl font-medium text-[#1A1A1A]" data-testid="checkout-total">${payTotal.toFixed(2)} CAD</span>
              </div>
            </div>

            {/* Honeypot: hidden from real users; bots that fill it are rejected */}
            <input
              type="text"
              name="company"
              tabIndex={-1}
              autoComplete="off"
              value={honeypot}
              onChange={(e) => setHoneypot(e.target.value)}
              aria-hidden="true"
              style={{ position: "absolute", left: "-9999px", width: 1, height: 1, opacity: 0 }}
            />

            {TURNSTILE_SITE_KEY && (
              <div className="mt-5 flex justify-center" data-testid="checkout-turnstile">
                <Turnstile
                  siteKey={TURNSTILE_SITE_KEY}
                  options={TURNSTILE_OPTIONS}
                  onSuccess={(token) => setCaptchaToken(token)}
                  onExpire={() => setCaptchaToken(null)}
                  onError={() => setCaptchaToken(null)}
                />
              </div>
            )}

            <button
              data-testid="place-order-button"
              onClick={placeOrder}
              disabled={placing || (TURNSTILE_SITE_KEY && !captchaToken)}
              className="w-full mt-6 inline-flex items-center justify-center gap-2 bg-[#8C7B6B] text-white text-xs tracking-[0.15em] uppercase font-semibold px-8 py-4 rounded-full hover:bg-[#75665A] transition-colors disabled:opacity-60"
            >
              {placing ? "Placing Order…" : <>Place Order <ArrowRight className="w-4 h-4" /></>}
            </button>
            <p className="text-xs text-[#6E675F] mt-4 text-center flex items-center justify-center gap-1">
              <ShieldCheck className="w-3.5 h-3.5" /> Protected checkout · order stays pending until your e-Transfer is received.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
