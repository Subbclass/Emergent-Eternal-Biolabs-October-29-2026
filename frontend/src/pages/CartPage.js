import { Link, useNavigate } from "react-router-dom";
import { Minus, Plus, Trash2, ArrowRight, ShoppingBag } from "lucide-react";
import { useCart } from "../context/CartContext";

export default function CartPage() {
  const { items, updateQuantity, removeItem, total } = useCart();
  const navigate = useNavigate();

  if (items.length === 0) {
    return (
      <div className="relative z-10 max-w-5xl mx-auto px-6 py-32 text-center">
        <ShoppingBag className="w-12 h-12 text-[#D4AF37] mx-auto mb-6" />
        <h1 className="font-display font-light text-4xl tracking-tighter text-[#1A1A1A]" data-testid="empty-cart-message">Your cart is empty</h1>
        <Link to="/" data-testid="continue-shopping-link" className="inline-flex items-center gap-2 mt-8 bg-[#D4AF37] text-[#1A1A1A] text-xs tracking-[0.15em] uppercase font-semibold px-8 py-4 rounded-full hover:bg-[#C5A028] transition-colors">
          Continue Shopping <ArrowRight className="w-4 h-4" />
        </Link>
      </div>
    );
  }

  return (
    <div className="relative z-10 max-w-5xl mx-auto px-6 lg:px-8 py-16">
      <h1 className="font-display font-light text-4xl sm:text-5xl tracking-tighter text-[#1A1A1A] mb-12">Your Cart</h1>

      <div className="space-y-6" data-testid="cart-items-list">
        {items.map((item) => (
          <div key={item.product_id} data-testid={`cart-item-${item.product_id}`} className="flex items-center gap-5 border-b border-[#E0E0D8] pb-6">
            <div className="w-20 h-20 bg-white rounded-lg overflow-hidden shrink-0">
              <img src={item.image_url} alt={item.name} className="w-full h-full object-cover" />
            </div>
            <div className="flex-1 min-w-0">
              <h3 className="font-display text-xl text-[#1A1A1A] truncate">{item.name} <span className="text-[#666660] text-base">{item.dosage}</span></h3>
              <p className="text-sm text-[#666660]">${item.price.toFixed(2)} CAD each</p>
            </div>
            <div className="flex items-center border border-[#E0E0D8] rounded-full">
              <button data-testid={`cart-qty-decrease-${item.product_id}`} onClick={() => updateQuantity(item.product_id, item.quantity - 1)} className="p-2 hover:text-[#D4AF37] transition-colors" aria-label="Decrease">
                <Minus className="w-3.5 h-3.5" />
              </button>
              <span className="w-8 text-center text-sm font-medium" data-testid={`cart-qty-${item.product_id}`}>{item.quantity}</span>
              <button data-testid={`cart-qty-increase-${item.product_id}`} onClick={() => updateQuantity(item.product_id, item.quantity + 1)} className="p-2 hover:text-[#D4AF37] transition-colors" aria-label="Increase">
                <Plus className="w-3.5 h-3.5" />
              </button>
            </div>
            <p className="w-24 text-right font-medium text-[#1A1A1A]">${(item.price * item.quantity).toFixed(2)}</p>
            <button data-testid={`cart-remove-${item.product_id}`} onClick={() => removeItem(item.product_id)} className="p-2 text-[#666660] hover:text-red-600 transition-colors" aria-label="Remove item">
              <Trash2 className="w-4 h-4" />
            </button>
          </div>
        ))}
      </div>

      <div className="mt-10 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-6">
        <div>
          <p className="text-xs tracking-[0.2em] uppercase font-semibold text-[#666660]">Total</p>
          <p className="text-3xl font-medium text-[#1A1A1A]" data-testid="cart-total">${total.toFixed(2)} <span className="text-sm text-[#666660]">CAD</span></p>
        </div>
        <button
          data-testid="proceed-to-checkout-button"
          onClick={() => navigate("/checkout")}
          className="inline-flex items-center gap-2 bg-[#D4AF37] text-[#1A1A1A] text-xs tracking-[0.15em] uppercase font-semibold px-10 py-4 rounded-full hover:bg-[#C5A028] hover:-translate-y-0.5 transition-transform duration-300"
        >
          Proceed to Checkout <ArrowRight className="w-4 h-4" />
        </button>
      </div>
    </div>
  );
}
