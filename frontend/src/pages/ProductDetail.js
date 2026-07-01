import { useState, useEffect } from "react";
import { useParams, Link } from "react-router-dom";
import { ArrowLeft, Minus, Plus, ShoppingBag, BadgeCheck, FlaskConical } from "lucide-react";
import { toast } from "sonner";
import api from "../lib/api";
import { useCart } from "../context/CartContext";

export default function ProductDetail() {
  const { id } = useParams();
  const [product, setProduct] = useState(null);
  const [qty, setQty] = useState(1);
  const [loading, setLoading] = useState(true);
  const [showLab, setShowLab] = useState(false);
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

  const hasLab = !!product.lab_result_url;
  const activeImage = showLab && hasLab ? product.lab_result_url : product.image_url;

  return (
    <div className="relative z-10 max-w-7xl mx-auto px-6 lg:px-8 py-12">
      <Link to="/" data-testid="back-to-shop-link" className="inline-flex items-center gap-2 text-xs tracking-[0.2em] uppercase font-semibold text-[#6E675F] hover:text-[#1A1A1A] transition-colors mb-10">
        <ArrowLeft className="w-4 h-4" /> Back to Shop
      </Link>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-12 lg:gap-20">
        <div>
          <div className="relative bg-white rounded-lg overflow-hidden aspect-square">
            <img src={activeImage} alt={showLab ? `${product.name} lab results` : product.name} className={`w-full h-full ${showLab ? "object-contain bg-white" : "object-cover"}`} data-testid="product-detail-image" />
            <span className="absolute top-4 right-4 inline-flex items-center gap-1 bg-white/90 backdrop-blur text-[#2D6A4F] text-[11px] tracking-[0.12em] uppercase font-semibold px-3 py-1.5 rounded-full border border-[#DDD7CF]" data-testid="product-detail-lab-certified">
              <BadgeCheck className="w-3.5 h-3.5" /> Lab Certified
            </span>
          </div>
          {hasLab ? (
            <button
              data-testid="see-lab-results-button"
              onClick={() => setShowLab((v) => !v)}
              className="mt-4 w-full inline-flex items-center justify-center gap-2 border border-[#8C7B6B] text-[#8C7B6B] text-xs tracking-[0.15em] uppercase font-semibold px-6 py-3 rounded-full hover:bg-[#8C7B6B] hover:text-white transition-colors duration-300"
            >
              <FlaskConical className="w-4 h-4" /> {showLab ? "View Product Photo" : "See Lab Results"}
            </button>
          ) : (
            <p className="mt-4 text-center text-xs tracking-[0.15em] uppercase text-[#6E675F]" data-testid="lab-results-pending">
              Lab results available on request
            </p>
          )}
        </div>

        <div className="flex flex-col justify-center">
          <p className="text-xs tracking-[0.3em] uppercase font-semibold text-[#8C7B6B] mb-3">{product.category}</p>
          <h1 className="font-display text-lg uppercase tracking-wide sm:text-3xl text-[#1A1A1A]" data-testid="product-detail-name">
            {product.name}
          </h1>
          <p className="text-lg text-[#6E675F] mt-2">{product.dosage} vial · Lyophilized</p>
          <p className="text-3xl font-medium text-[#1A1A1A] mt-6" data-testid="product-detail-price">
            ${product.price.toFixed(2)} <span className="text-sm text-[#6E675F]">CAD</span>
          </p>
          <p className="text-base leading-relaxed text-[#6E675F] mt-6 max-w-lg">{product.description}</p>

          {product.in_stock ? (
            <>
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
                  className="flex-1 sm:flex-none inline-flex items-center justify-center gap-2 bg-[#8C7B6B] text-white text-xs tracking-[0.15em] uppercase font-semibold px-8 py-4 rounded-full hover:bg-[#75665A] hover:-translate-y-0.5 transition-transform duration-300"
                >
                  <ShoppingBag className="w-4 h-4" /> Add to Cart
                </button>
              </div>
              {product.stock_quantity > 0 && product.stock_quantity <= 5 && (
                <p className="mt-4 text-xs tracking-[0.15em] uppercase font-semibold text-[#8C7B6B]" data-testid="low-stock-label">
                  Only {product.stock_quantity} left in stock
                </p>
              )}
            </>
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

