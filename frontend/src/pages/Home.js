import { useState, useEffect } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, Plus, Star, BadgeCheck } from "lucide-react";
import { toast } from "sonner";
import api from "../lib/api";
import { useCart } from "../context/CartContext";

const CATEGORIES = ["All", "Weight Loss", "Recovery & Healing", "Growth Hormone", "Skin & Anti-Aging", "Cognitive & Energy", "Hormone & Libido", "Supplies"];

function ProductCard({ p, i, onAdd }) {
  return (
    <Link
      to={`/product/${p.id}`}
      data-testid={`product-card-${p.id}`}
      className="group animate-fade-in"
      style={{ animationDelay: `${i * 50}ms` }}
    >
      <div className="relative bg-white rounded-lg overflow-hidden aspect-[4/3] mb-5 transition-all duration-300 group-hover:-translate-y-1 group-hover:shadow-[0_20px_50px_-20px_rgba(140,123,107,0.35)]">
        <img src={p.image_url} alt={p.name} className="w-full h-full object-cover" loading="lazy" />
        {p.featured && (
          <span className="absolute top-3 left-3 inline-flex items-center gap-1 bg-[#8C7B6B] text-white text-[10px] tracking-[0.15em] uppercase font-semibold px-2.5 py-1 rounded-full" data-testid={`best-seller-badge-${p.id}`}>
            <Star className="w-3 h-3 fill-white" /> Best Seller
          </span>
        )}
        <span className="absolute top-3 right-3 inline-flex items-center gap-1 bg-white/90 backdrop-blur text-[#2D6A4F] text-[10px] tracking-[0.12em] uppercase font-semibold px-2.5 py-1 rounded-full border border-[#DDD7CF]" data-testid={`lab-certified-badge-${p.id}`}>
          <BadgeCheck className="w-3 h-3" /> Lab Certified
        </span>
        {!p.in_stock && (
          <div className="absolute inset-0 bg-white/70 flex items-center justify-center">
            <span className="text-xs tracking-[0.2em] uppercase font-semibold text-[#6E675F]">Out of Stock</span>
          </div>
        )}
      </div>
      <div className="flex items-start justify-between gap-4">
        <div>
          <p className="text-xs tracking-[0.2em] uppercase font-semibold text-[#8C7B6B] mb-1">{p.category}</p>
          <h3 className="font-product text-sm sm:text-base uppercase tracking-wider text-[#1A1A1A]">
            {p.name} <span className="normal-case text-[#6E675F] text-xs">{p.dosage}</span>
          </h3>
          <p className="text-base text-[#1A1A1A] font-medium mt-1" data-testid={`product-price-${p.id}`}>
            ${p.price.toFixed(2)} <span className="text-xs text-[#6E675F]">CAD</span>
          </p>
        </div>
        {p.in_stock && (
          <button
            data-testid={`add-to-cart-button-${p.id}`}
            onClick={(e) => onAdd(e, p)}
            className="shrink-0 w-10 h-10 rounded-full border border-[#DDD7CF] flex items-center justify-center hover:bg-[#8C7B6B] hover:border-[#8C7B6B] transition-colors duration-300"
            aria-label={`Add ${p.name} to cart`}
          >
            <Plus className="w-4 h-4 text-[#1A1A1A]" />
          </button>
        )}
      </div>
    </Link>
  );
}

export default function Home() {
  const [products, setProducts] = useState([]);
  const [bestSellers, setBestSellers] = useState([]);
  const [category, setCategory] = useState("All");
  const [loading, setLoading] = useState(true);
  const { addItem } = useCart();

  useEffect(() => {
    api.get("/products", { params: { featured: true } })
      .then(({ data }) => setBestSellers(data))
      .catch(() => {});
  }, []);

  useEffect(() => {
    setLoading(true);
    api.get("/products", { params: category !== "All" ? { category } : {} })
      .then(({ data }) => setProducts(data))
      .catch(() => toast.error("Failed to load products"))
      .finally(() => setLoading(false));
  }, [category]);

  const handleAdd = (e, product) => {
    e.preventDefault();
    addItem(product);
    toast.success(`${product.name} added to cart`);
  };

  return (
    <div className="relative z-10">
      <section className="max-w-7xl mx-auto px-6 lg:px-8 pt-20 pb-16">
        <p className="text-xs tracking-[0.3em] uppercase font-semibold text-[#8C7B6B] mb-5 animate-fade-in">
          Research-Grade · Third-Party Tested
        </p>
        <h1 className="font-display text-3xl sm:text-4xl lg:text-5xl tracking-wide uppercase leading-tight text-[#1A1A1A] max-w-3xl animate-fade-in" data-testid="hero-heading">
          Premium peptides,<br />
          <span className="text-[#8C7B6B]">engineered</span> to endure.
        </h1>
        <p className="text-base leading-relaxed text-[#6E675F] max-w-xl mt-6 animate-fade-in">
          Eternal Biolabs supplies high-purity research compounds with transparent sourcing.
          Simple checkout, pay by Interac e-Transfer.
        </p>
        <a href="#catalog" data-testid="hero-shop-button"
          className="inline-flex items-center gap-2 mt-8 bg-[#8C7B6B] text-[#1A1A1A] text-xs tracking-[0.15em] uppercase font-semibold px-8 py-4 rounded-full hover:bg-[#75665A] hover:-translate-y-0.5 transition-transform duration-300">
          Browse Catalog <ArrowRight className="w-4 h-4" />
        </a>
      </section>

      {category === "All" && bestSellers.length > 0 && (
        <section className="max-w-7xl mx-auto px-6 lg:px-8 pb-16" data-testid="best-sellers-section">
          <div className="flex items-center gap-3 mb-10">
            <Star className="w-5 h-5 text-[#8C7B6B] fill-[#8C7B6B]" />
            <h2 className="font-display text-lg sm:text-xl uppercase tracking-wide text-[#1A1A1A]">Best Sellers</h2>
            <div className="flex-1 h-px bg-[#DDD7CF]" />
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-x-8 gap-y-14" data-testid="best-sellers-grid">
            {bestSellers.slice(0, 8).map((p, i) => (
              <ProductCard key={p.id} p={p} i={i} onAdd={handleAdd} />
            ))}
          </div>
        </section>
      )}

      <section id="catalog" className="max-w-7xl mx-auto px-6 lg:px-8 pb-8">
        <div className="flex items-center gap-3 mb-8">
          <h2 className="font-display text-lg sm:text-xl uppercase tracking-wide text-[#1A1A1A]">
            {category === "All" ? "All Products" : category}
          </h2>
          <div className="flex-1 h-px bg-[#DDD7CF]" />
        </div>
        <div className="flex flex-wrap gap-2 mb-12" data-testid="category-filter">
          {CATEGORIES.map((c) => (
            <button
              key={c}
              data-testid={`category-filter-${c.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`}
              onClick={() => setCategory(c)}
              className={`text-xs tracking-[0.15em] uppercase font-semibold px-5 py-2.5 rounded-full border transition-colors duration-300 ${
                category === c
                  ? "bg-[#1A1A1A] text-[#F7F5F2] border-[#1A1A1A]"
                  : "bg-transparent text-[#6E675F] border-[#DDD7CF] hover:border-[#8C7B6B] hover:text-[#1A1A1A]"
              }`}
            >
              {c}
            </button>
          ))}
        </div>

        {loading ? (
          <div className="flex justify-center py-24">
            <div className="w-8 h-8 border-2 border-[#8C7B6B] border-t-transparent rounded-full animate-spin" />
          </div>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-x-8 gap-y-16" data-testid="product-catalog-grid">
            {products.map((p, i) => (
              <ProductCard key={p.id} p={p} i={i} onAdd={handleAdd} />
            ))}
          </div>
        )}
        {!loading && products.length === 0 && (
          <p className="text-center text-[#6E675F] py-24" data-testid="no-products-message">No products in this category yet.</p>
        )}
      </section>
    </div>
  );
}
