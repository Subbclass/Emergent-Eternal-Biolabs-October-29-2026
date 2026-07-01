import { useState, useEffect } from "react";
import { useParams, Link } from "react-router-dom";
import { ArrowLeft, Minus, Plus, ShoppingBag } from "lucide-react";
import { toast } from "sonner";
import api from "../lib/api";
import { useCart } from "../context/CartContext";

export default function ProductDetail() {
  const { id } = useParams();
  const [product, setProduct] = useState(null);
  const [qty, setQty] = useState(1);
  const [loading, setLoading] = useState(true);
  const { addItem } = useCart();

  useEffect(() => {
    api.get(`/products/${id}`)
      .then(({ data }) => setProduct(data))
      .catch(() => toast.error("Product not found"))
      .finally(() => setLoading(false));
  }, [id]);

  if (loading) {
    return (
      <div className="relative z-10 flex justify-center py-40">
        <div className="w-8 h-8 border-2 border-[#8C7B6B] border-t-transparent rounded-full animate-spin" />
      </div>
    );
  }
  if (!product) {
    return <p className="relative z-10 text-center text-[#6E675F] py-40">Product not found.</p>;
  }

  return (
    <div className="relative z-10 max-w-7xl mx-auto px-6 lg:px-8 py-12">
      <Link to="/" data-testid="back-to-shop-link" className="inline-flex items-center gap-2 text-xs tracking-[0.2em] uppercase font-semibold text-[#6E675F] hover:text-[#1A1A1A] transition-colors mb-10">
        <ArrowLeft className="w-4 h-4" /> Back to Shop
      </Link>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-12 lg:gap-20">
        <div className="bg-white rounded-lg overflow-hidden aspect-square">
          <img src={product.image_url} alt={product.name} className="w-full h-full object-cover" />
        </div>

        <div className="flex flex-col justify-center">
          <p className="text-xs tracking-[0.3em] uppercase font-semibold text-[#8C7B6B] mb-3">{product.category}</p>
          <h1 className="font-display text-lg uppercase tracking-wide sm:text-3xl uppercase tracking-wide text-[#1A1A1A]" data-testid="product-detail-name">
            {product.name}
          </h1>
          <p className="text-lg text-[#6E675F] mt-2">{product.dosage} vial · Lyophilized</p>
          <p className="text-3xl font-medium text-[#1A1A1A] mt-6" data-testid="product-detail-price">
            ${product.price.toFixed(2)} <span className="text-sm text-[#6E675F]">CAD</span>
          </p>
          <p className="text-base leading-relaxed text-[#6E675F] mt-6 max-w-lg">{product.description}</p>

          {product.in_stock ? (
            <div className="flex items-center gap-4 mt-10">
              <div className="flex items-center border border-[#DDD7CF] rounded-full">
                <button data-testid="qty-decrease-button" onClick={() => setQty(Math.max(1, qty - 1))} className="p-3 hover:text-[#8C7B6B] transition-colors" aria-label="Decrease quantity">
                  <Minus className="w-4 h-4" />
                </button>
                <span className="w-10 text-center font-medium" data-testid="qty-value">{qty}</span>
                <button data-testid="qty-increase-button" onClick={() => setQty(qty + 1)} className="p-3 hover:text-[#8C7B6B] transition-colors" aria-label="Increase quantity">
                  <Plus className="w-4 h-4" />
                </button>
              </div>
              <button
                data-testid="add-to-cart-button"
                onClick={() => { addItem(product, qty); toast.success(`${product.name} added to cart`); }}
                className="flex-1 sm:flex-none inline-flex items-center justify-center gap-2 bg-[#8C7B6B] text-[#1A1A1A] text-xs tracking-[0.15em] uppercase font-semibold px-8 py-4 rounded-full hover:bg-[#75665A] hover:-translate-y-0.5 transition-transform duration-300"
              >
                <ShoppingBag className="w-4 h-4" /> Add to Cart
              </button>
            </div>
          ) : (
            <p className="mt-10 text-sm tracking-[0.2em] uppercase font-semibold text-[#6E675F]" data-testid="out-of-stock-label">Currently out of stock</p>
          )}

          <p className="text-xs text-[#6E675F] mt-10 border-t border-[#DDD7CF] pt-5 max-w-lg">
            For laboratory research use only. Not for human or veterinary consumption.
          </p>
        </div>
      </div>
    </div>
  );
}
