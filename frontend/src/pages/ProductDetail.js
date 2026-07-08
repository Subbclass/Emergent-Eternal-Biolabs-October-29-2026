import { useState, useEffect, useCallback } from "react";
import { useParams, Link } from "react-router-dom";
import { ArrowLeft, Minus, Plus, ShoppingBag, BadgeCheck, FlaskConical, ShieldCheck, FileText, Download } from "lucide-react";
import { toast } from "sonner";
import api from "../lib/api";
import { useCart } from "../context/CartContext";
import { StarRating } from "../components/StarRating";
import { Seo } from "../components/Seo";
import { NotifyMe } from "../components/NotifyMe";
import { ReconstitutionCalculator } from "../components/ReconstitutionCalculator";
import { ProductReviews } from "../components/ProductReviews";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui/tabs";

function CoaRow({ label, value }) {
  return (
    <div className="flex justify-between gap-4 py-2 border-b border-[#DDD7CF] last:border-0">
      <span className="text-xs tracking-[0.1em] uppercase text-[#6E675F]">{label}</span>
      <span className="text-sm font-semibold text-[#1A1A1A] text-right">{value}</span>
    </div>
  );
}

export default function ProductDetail() {
  const { id } = useParams();
  const [product, setProduct] = useState(null);
  const [qty, setQty] = useState(1);
  const [loading, setLoading] = useState(true);
  const [showLab, setShowLab] = useState(false);
  const { addItem, tiers } = useCart();

  const loadProduct = useCallback(() => {
    api.get(`/products/${id}`)
      .then(({ data }) => setProduct(data))
      .catch(() => toast.error("Product not found"))
      .finally(() => setLoading(false));
  }, [id]);

  useEffect(() => { loadProduct(); }, [loadProduct]);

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
  const paragraphs = (product.long_description || product.description || "").split(/\n\n+/).filter(Boolean);
  const hasCoa = product.purity || product.lot_number || product.coa_lab || product.coa_file_url;

  return (
    <div className="relative z-10 max-w-7xl mx-auto px-6 lg:px-8 py-12">
      <Seo
        title={`${product.name} ${product.dosage}`.trim()}
        description={product.description || undefined}
        path={`/product/${product.id}`}
        image={product.image_url}
        jsonLd={{
          "@context": "https://schema.org",
          "@type": "Product",
          name: `${product.name} ${product.dosage}`.trim(),
          image: product.image_url,
          description: product.description,
          sku: product.id,
          brand: { "@type": "Brand", name: "Eternal Biolabs" },
          offers: {
            "@type": "Offer",
            priceCurrency: "CAD",
            price: product.price.toFixed(2),
            availability: product.in_stock ? "https://schema.org/InStock" : "https://schema.org/OutOfStock",
            url: `${window.location.origin}/product/${product.id}`,
          },
          ...(product.rating_count > 0 && {
            aggregateRating: {
              "@type": "AggregateRating",
              ratingValue: product.rating_avg,
              reviewCount: product.rating_count,
            },
          }),
        }}
      />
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
          <h1 className="font-product text-lg uppercase tracking-wide sm:text-3xl text-[#1A1A1A]" data-testid="product-detail-name">
            {product.name}
          </h1>
          <p className="text-lg text-[#6E675F] mt-2">{product.dosage} vial · Lyophilized</p>

          {product.rating_count > 0 && (
            <div className="mt-3">
              <StarRating value={product.rating_avg} showValue count={product.rating_count} />
            </div>
          )}

          <p className="text-3xl font-medium text-[#1A1A1A] mt-6" data-testid="product-detail-price">
            ${product.price.toFixed(2)} <span className="text-sm text-[#6E675F]">CAD</span>
          </p>

          {(() => {
            const productTiers = product.volume_tiers?.length ? product.volume_tiers : tiers;
            if (!productTiers?.length) return null;
            return (
              <div className="mt-4 flex flex-wrap gap-2" data-testid="product-volume-tiers">
                {[...productTiers].sort((a, b) => a.min_qty - b.min_qty).map((t) => (
                  <span key={`${t.min_qty}-${t.percent}`} className="inline-flex items-center text-[11px] font-semibold text-[#8A6D2F] bg-[#D4B36A]/10 border border-[#D4B36A]/40 rounded-full px-3 py-1">
                    Buy {t.min_qty}+ · {t.percent}% off
                  </span>
                ))}
              </div>
            );
          })()}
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
            <div className="mt-10">
              <p className="text-sm tracking-[0.2em] uppercase font-semibold text-[#6E675F]" data-testid="out-of-stock-label">Currently out of stock</p>
              <NotifyMe productId={product.id} />
            </div>
          )}

          {/* COA quick panel */}
          {hasCoa && (
            <div className="mt-8 border border-[#DDD7CF] rounded-lg bg-white p-5" data-testid="coa-panel">
              <div className="flex items-center gap-2 mb-3">
                <ShieldCheck className="w-4 h-4 text-[#2D6A4F]" />
                <span className="text-xs tracking-[0.15em] uppercase font-semibold text-[#1A1A1A]">Certificate of Analysis</span>
              </div>
              {product.purity && <CoaRow label="Purity (HPLC)" value={<span data-testid="coa-purity" className="text-[#2D6A4F]">{product.purity}</span>} />}
              <CoaRow label="Identity" value="Mass Spec Confirmed" />
              {product.lot_number && <CoaRow label="Lot Number" value={<span data-testid="coa-lot">{product.lot_number}</span>} />}
              {product.coa_test_date && <CoaRow label="Test Date" value={product.coa_test_date} />}
              {product.coa_lab && <CoaRow label="Tested By" value={product.coa_lab} />}
              {product.coa_file_url && (
                <a href={product.coa_file_url} target="_blank" rel="noopener noreferrer" data-testid="download-coa-link"
                  className="mt-4 w-full inline-flex items-center justify-center gap-2 bg-[#EFEBE6] text-[#1A1A1A] text-xs tracking-[0.15em] uppercase font-semibold px-6 py-3 rounded-full hover:bg-[#DDD7CF] transition-colors">
                  <Download className="w-4 h-4" /> Download Full COA
                </a>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Detail tabs: description / references / calculator */}
      <div className="mt-16 max-w-4xl">
        <Tabs defaultValue="details">
          <TabsList className="mb-6">
            <TabsTrigger value="details" data-testid="tab-details">Details</TabsTrigger>
            <TabsTrigger value="research" data-testid="tab-research">Research & References</TabsTrigger>
            <TabsTrigger value="calculator" data-testid="tab-calculator">Reconstitution</TabsTrigger>
          </TabsList>

          <TabsContent value="details">
            <div className="space-y-5" data-testid="long-description">
              {paragraphs.map((para, i) => {
                const lines = para.split("\n");
                const isHeading = lines.length > 1 && lines[0].length < 40;
                const key = `${i}-${lines[0].slice(0, 30)}`;
                return isHeading ? (
                  <div key={key}>
                    <h3 className="font-display text-sm uppercase tracking-wide text-[#1A1A1A] mb-2">{lines[0]}</h3>
                    <p className="text-base leading-relaxed text-[#6E675F]">{lines.slice(1).join(" ")}</p>
                  </div>
                ) : (
                  <p key={key} className="text-base leading-relaxed text-[#6E675F]">{para}</p>
                );
              })}
            </div>
          </TabsContent>

          <TabsContent value="research">
            {product.references && product.references.length > 0 ? (
              <ul className="space-y-3" data-testid="references-list">
                {product.references.map((ref, i) => (
                  <li key={`${i}-${ref.slice(0, 30)}`} className="flex gap-3 text-sm text-[#6E675F]">
                    <FileText className="w-4 h-4 text-[#8C7B6B] shrink-0 mt-0.5" />
                    <span>{ref}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-[#6E675F]">References available on request.</p>
            )}
          </TabsContent>

          <TabsContent value="calculator">
            <ReconstitutionCalculator dosage={product.dosage} />
          </TabsContent>
        </Tabs>
      </div>

      {/* Reviews */}
      <div className="mt-16 max-w-4xl border-t border-[#DDD7CF] pt-12">
        <ProductReviews productId={product.id} onRatingChange={loadProduct} />
      </div>

      <p className="text-xs text-[#6E675F] mt-16 border-t border-[#DDD7CF] pt-6 max-w-4xl">
        For laboratory research use only. Not for human or veterinary consumption.
      </p>
    </div>
  );
}
