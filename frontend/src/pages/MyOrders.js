import { useState, useEffect } from "react";
import { Link } from "react-router-dom";
import { Package } from "lucide-react";
import api from "../lib/api";
import { useAuth } from "../context/AuthContext";
import { StatusBadge } from "../components/StatusBadge";

export default function MyOrders() {
  const { user, loading: authLoading, login } = useAuth();
  const [orders, setOrders] = useState([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!user) return;
    api.get("/orders/my")
      .then(({ data }) => setOrders(data))
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [user]);

  if (authLoading || (user && loading)) {
    return (
      <div className="relative z-10 flex justify-center py-40">
        <div className="w-8 h-8 border-2 border-[#D4AF37] border-t-transparent rounded-full animate-spin" />
      </div>
    );
  }

  if (!user) {
    return (
      <div className="relative z-10 max-w-md mx-auto px-6 py-32 text-center">
        <h1 className="font-display font-light text-4xl tracking-tighter text-[#1A1A1A]">Sign in to view your orders</h1>
        <button data-testid="orders-signin-button" onClick={login} className="mt-8 bg-[#D4AF37] text-[#1A1A1A] text-xs tracking-[0.15em] uppercase font-semibold px-10 py-4 rounded-full hover:bg-[#C5A028] transition-colors">
          Sign In with Google
        </button>
      </div>
    );
  }

  return (
    <div className="relative z-10 max-w-5xl mx-auto px-6 lg:px-8 py-16">
      <h1 className="font-display font-light text-4xl sm:text-5xl tracking-tighter text-[#1A1A1A] mb-12">My Orders</h1>

      {orders.length === 0 ? (
        <div className="text-center py-20">
          <Package className="w-12 h-12 text-[#D4AF37] mx-auto mb-5" />
          <p className="text-[#666660]" data-testid="no-orders-message">You haven't placed any orders yet.</p>
        </div>
      ) : (
        <div className="space-y-5" data-testid="my-orders-list">
          {orders.map((o) => (
            <Link
              key={o.id}
              to={`/order/${o.id}`}
              data-testid={`order-row-${o.order_number}`}
              className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border border-[#E0E0D8] rounded-lg p-6 bg-white hover:border-[#D4AF37] transition-colors"
            >
              <div>
                <p className="font-medium text-[#1A1A1A]">{o.order_number}</p>
                <p className="text-sm text-[#666660] mt-1">
                  {new Date(o.created_at).toLocaleDateString()} · {o.items.reduce((s, i) => s + i.quantity, 0)} item(s)
                </p>
              </div>
              <div className="flex items-center gap-5">
                <StatusBadge status={o.status} />
                <p className="text-lg font-medium text-[#1A1A1A]">${o.total.toFixed(2)}</p>
              </div>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
