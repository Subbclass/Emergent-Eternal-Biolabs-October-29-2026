import { useState, useEffect } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, Plus } from "lucide-react";
import { toast } from "sonner";
import api from "../lib/api";
import { useCart } from "../context/CartContext";

const CATEGORIES = ["All", "Recovery", "Growth Hormone", "Metabolic", "Cosmetic", "Wellness"];

export default function Home() {
  const [products, setProducts] = useState([]);
  const [category, setCategory] = useState("All");
  const [loading, setLoading] = useState(true);
  const { addItem } = useCart();

  useEffect(() => {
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
        <p className="text-xs tracking-[0.3em] uppercase font-semibold text-[#D4AF37] mb-5 animate-fade-in">
          Research-Grade · Third-Party Tested
        </p>
        <h1 className="font-display font-light text-4xl sm:text-5xl lg:text-6xl tracking-tighter leading-none text-[#1A1A1A] max-w-3xl animate-fade-in" data-testid="hero-heading">
          Premium peptides,<br />
          <span className="italic text-[#D4AF37]">illuminated</span> by science.
        </h1>
        <p className="text-base leading-relaxed text-[#666660] max-w-xl mt-6 animate-fade-in">
          Solara Peptides supplies high-purity research compounds with transparent sourcing.
          Simple checkout, pay by Interac e-Transfer.
        </p>
        <a href="#catalog" data-testid="hero-shop-button"
          className="inline-flex items-center gap-2 mt-8 bg-[#D4AF37] text-[#1A1A1A] text-xs tracking-[0.15em] uppercase font-semibold px-8 py-4 rounded-full hover:bg-[#C5A028] hover:-translate-y-0.5 transition-transform duration-300">
          Browse Catalog <ArrowRight className="w-4 h-4" />
        </a>
      </section>

      <section id="catalog" className="max-w-7xl mx-auto px-6 lg:px-8 pb-8">
        <div className="flex flex-wrap gap-2 mb-12" data-testid="category-filter">
          {CATEGORIES.map((c) => (
            <button
              key={c}
              data-testid={`category-filter-${c.toLowerCase().replace(/\s+/g, "-")}`}
              onClick={() => setCategory(c)}
              className={`text-xs tracking-[0.15em] uppercase font-semibold px-5 py-2.5 rounded-full border transition-colors duration-300 ${
                category === c
                  ? "bg-[#1A1A1A] text-[#FCFCFA] border-[#1A1A1A]"
                  : "bg-transparent text-[#666660] border-[#E0E0D8] hover:border-[#D4AF37] hover:text-[#1A1A1A]"
              }`}
            >
              {c}
            </button>
          ))}
        </div>

        {loading ? (
          <div className="flex justify-center py-24">
            <div className="w-8 h-8 border-2 border-[#D4AF37] border-t-transparent rounded-full animate-spin" />
          </div>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-x-8 gap-y-16" data-testid="product-catalog-grid">
            {products.map((p, i) => (
              <Link
                key={p.id}
                to={`/product/${p.id}`}
                data-testid={`product-card-${p.id}`}
                className="group animate-fade-in"
                style={{ animationDelay: `${i * 60}ms` }}
              >
                <div className="relative bg-white rounded-lg overflow-hidden aspect-[4/3] mb-5 transition-all duration-300 group-hover:-translate-y-1 group-hover:shadow-[0_20px_50px_-20px_rgba(212,175,55,0.35)]">
                  <img src={p.image_url} alt={p.name} className="w-full h-full object-cover" loading="lazy" />
                  {!p.in_stock && (
                    <div className="absolute inset-0 bg-white/70 flex items-center justify-center">
                      <span className="text-xs tracking-[0.2em] uppercase font-semibold text-[#666660]">Out of Stock</span>
                    </div>
                  )}
                </div>
                <div className="flex items-start justify-between gap-4">
                  <div>
                    <p className="text-xs tracking-[0.2em] uppercase font-semibold text-[#D4AF37] mb-1">{p.category}</p>
                    <h3 className="font-display text-xl sm:text-2xl text-[#1A1A1A]">
                      {p.name} <span className="text-[#666660] text-lg">{p.dosage}</span>
                    </h3>
                    <p className="text-base text-[#1A1A1A] font-medium mt-1" data-testid={`product-price-${p.id}`}>
                      ${p.price.toFixed(2)} <span className="text-xs text-[#666660]">CAD</span>
                    </p>
                  </div>
                  {p.in_stock && (
                    <button
                      data-testid={`add-to-cart-button-${p.id}`}
                      onClick={(e) => handleAdd(e, p)}
                      className="shrink-0 w-10 h-10 rounded-full border border-[#E0E0D8] flex items-center justify-center hover:bg-[#D4AF37] hover:border-[#D4AF37] transition-colors duration-300"
                      aria-label={`Add ${p.name} to cart`}
                    >
                      <Plus className="w-4 h-4 text-[#1A1A1A]" />
                    </button>
                  )}
                </div>
              </Link>
            ))}
          </div>
        )}
        {!loading && products.length === 0 && (
          <p className="text-center text-[#666660] py-24" data-testid="no-products-message">No products in this category yet.</p>
        )}
      </section>
    </div>
  );
}
