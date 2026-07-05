import { useState, useEffect, useRef } from "react";
import { useNavigate } from "react-router-dom";
import { Mail, ShieldCheck, ArrowRight } from "lucide-react";
import { Turnstile } from "@marsidev/react-turnstile";
import { toast } from "sonner";
import api from "../lib/api";
import { useAuth } from "../context/AuthContext";
import { useCart } from "../context/CartContext";

const TURNSTILE_SITE_KEY = process.env.REACT_APP_TURNSTILE_SITE_KEY;
const TURNSTILE_OPTIONS = { theme: "light" };

export default function Checkout() {
  const { user, loading: authLoading, login } = useAuth();
  const { items, subtotal, discountPercent, discountAmount, shipping, total, clearCart } = useCart();
  const [settings, setSettings] = useState(null);
  const [placing, setPlacing] = useState(false);
  const [captchaToken, setCaptchaToken] = useState(null);
  const [honeypot, setHoneypot] = useState("");
  const mountedAt = useRef(Date.now());
  const navigate = useNavigate();

  useEffect(() => {
    api.get("/settings").then(({ data }) => setSettings(data)).catch(() => {});
  }, []);

  const placeOrder = async () => {
    if (TURNSTILE_SITE_KEY && !captchaToken) {
      toast.error("Please complete the human verification.");
      return;
    }
    setPlacing(true);
    try {
      const { data } = await api.post("/orders", {
        items: items.map((i) => ({ product_id: i.product_id, quantity: i.quantity })),
        turnstile_token: captchaToken,
        elapsed_ms: Date.now() - mountedAt.current,
        company: honeypot,
      });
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
      <h1 className="font-display text-lg uppercase tracking-wide sm:text-3xl uppercase tracking-wide text-[#1A1A1A] mb-12">Checkout</h1>

      <div className="grid grid-cols-1 lg:grid-cols-5 gap-12">
        <div className="lg:col-span-3">
          <div className="border-2 border-[#8C7B6B] rounded-lg p-8 bg-white" data-testid="checkout-etransfer-instructions">
            <div className="flex items-center gap-3 mb-6">
              <Mail className="w-6 h-6 text-[#8C7B6B]" />
              <h2 className="font-display text-lg sm:text-xl uppercase tracking-wide text-[#1A1A1A]">Payment by Interac e-Transfer</h2>
            </div>
            <ol className="space-y-5">
              <li className="flex gap-4">
                <span className="shrink-0 w-7 h-7 rounded-full bg-[#8C7B6B] text-[#1A1A1A] text-sm font-bold flex items-center justify-center">1</span>
                <p className="text-base leading-relaxed text-[#1A1A1A]">
                  Send <strong data-testid="checkout-amount" className="text-[#8C7B6B]">${total.toFixed(2)} CAD</strong> to{" "}
                  <strong data-testid="checkout-etransfer-email">{settings?.etransfer_email || "…"}</strong>
                  {settings?.etransfer_name && <> (recipient: <strong>{settings.etransfer_name}</strong>)</>}
                </p>
              </li>
              <li className="flex gap-4">
                <span className="shrink-0 w-7 h-7 rounded-full bg-[#8C7B6B] text-[#1A1A1A] text-sm font-bold flex items-center justify-center">2</span>
                <p className="text-base leading-relaxed text-[#1A1A1A]">
                  Send it from <strong data-testid="checkout-user-email">{user.email}</strong> — the email on your account. We match the sender email and exact amount to verify your payment.
                </p>
              </li>
              <li className="flex gap-4">
                <span className="shrink-0 w-7 h-7 rounded-full bg-[#8C7B6B] text-[#1A1A1A] text-sm font-bold flex items-center justify-center">3</span>
                <p className="text-base leading-relaxed text-[#1A1A1A]">
                  Include your order number (shown after you place the order) in the transfer message.
                </p>
              </li>
            </ol>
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
            <div className="border-t border-[#DDD7CF] mt-5 pt-5 space-y-2">
              <div className="flex justify-between text-sm">
                <span className="text-[#6E675F]">Subtotal</span>
                <span className="text-[#1A1A1A]" data-testid="checkout-subtotal">${subtotal.toFixed(2)}</span>
              </div>
              {discountPercent > 0 && (
                <div className="flex justify-between text-sm" data-testid="checkout-discount-row">
                  <span className="text-[#2D6A4F] font-medium">Volume discount ({discountPercent}%)</span>
                  <span className="text-[#2D6A4F] font-medium" data-testid="checkout-discount-amount">−${discountAmount.toFixed(2)}</span>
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
                <span className="text-2xl font-medium text-[#1A1A1A]" data-testid="checkout-total">${total.toFixed(2)} CAD</span>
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
