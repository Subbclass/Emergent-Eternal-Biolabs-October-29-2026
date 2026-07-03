import { useState, useEffect, useMemo } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, Plus, Star, BadgeCheck, Search } from "lucide-react";
import { toast } from "sonner";
import api from "../lib/api";
import { useCart } from "../context/CartContext";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "../components/ui/select";

const CATEGORY_ORDER = ["Weight Loss", "Recovery & Healing", "Growth Hormone", "Skin & Anti-Aging", "Cognitive & Energy", "Hormone & Libido", "Supplies"];

const SORTS = {
  featured: { label: "Featured", fn: (a, b) => (b.featured === a.featured ? a.name.localeCompare(b.name) : b.featured - a.featured) },
  name: { label: "Name A–Z", fn: (a, b) => a.name.localeCompare(b.name) },
  "price-asc": { label: "Price: Low to High", fn: (a, b) => a.price - b.price },
  "price-desc": { label: "Price: High to Low", fn: (a, b) => b.price - a.price },
};

const slug = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, "-");

function ProductCard({ p, i, onAdd }) {
  return (
    <Link
      to={`/product/${p.id}`}
      data-testid={`product-card-${p.id}`}
      className="group animate-fade-in"
      style={{ animationDelay: `${Math.min(i, 8) * 50}ms` }}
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

function CategorySection({ category, products, onAdd }) {
  return (
    <section id={`cat-${slug(category)}`} className="scroll-mt-36 mb-20" data-testid={`category-section-${slug(category)}`}>
      <div className="flex items-baseline gap-3 mb-8">
        <h2 className="font-display text-lg sm:text-xl uppercase tracking-wide text-[#1A1A1A]">{category}</h2>
        <span className="text-xs font-semibold text-[#8C7B6B]">{products.length} {products.length === 1 ? "product" : "products"}</span>
        <div className="flex-1 h-px bg-[#DDD7CF]" />
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-x-8 gap-y-14">
        {products.map((p, i) => (
          <ProductCard key={p.id} p={p} i={i} onAdd={onAdd} />
        ))}
      </div>
    </section>
  );
}

export default function Home() {
  const [products, setProducts] = useState([]);
  const [category, setCategory] = useState("All");
  const [query, setQuery] = useState("");
  const [sortBy, setSortBy] = useState("featured");
  const [loading, setLoading] = useState(true);
  const { addItem } = useCart();

  useEffect(() => {
    api.get("/products")
      .then(({ data }) => setProducts(data))
      .catch(() => toast.error("Failed to load products"))
      .finally(() => setLoading(false));
  }, []);

  const handleAdd = (e, product) => {
    e.preventDefault();
    addItem(product);
    toast.success(`${product.name} added to cart`);
  };

  const bestSellers = useMemo(() => products.filter((p) => p.featured), [products]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    let list = products;
    if (q) {
      list = list.filter((p) =>
        `${p.name} ${p.dosage} ${p.category}`.toLowerCase().includes(q)
      );
    }
    if (category !== "All") list = list.filter((p) => p.category === category);
    return [...list].sort(SORTS[sortBy].fn);
  }, [products, query, category, sortBy]);

  const grouped = useMemo(() => {
    const known = CATEGORY_ORDER.filter((c) => filtered.some((p) => p.category === c));
    const extras = [...new Set(filtered.map((p) => p.category))].filter((c) => !CATEGORY_ORDER.includes(c));
    return [...known, ...extras].map((c) => [c, filtered.filter((p) => p.category === c)]);
  }, [filtered]);

  const counts = useMemo(() => {
    const m = { All: products.length };
    products.forEach((p) => { m[p.category] = (m[p.category] || 0) + 1; });
    return m;
  }, [products]);

  const searching = query.trim().length > 0;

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

      {!searching && category === "All" && bestSellers.length > 0 && (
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

      <div id="catalog" className="scroll-mt-20">
        {/* Sticky browse bar: search + sort + category nav */}
        <div className="sticky top-16 z-30 bg-[#F7F5F2]/90 backdrop-blur-xl border-y border-[#DDD7CF]/60">
          <div className="max-w-7xl mx-auto px-6 lg:px-8 py-3 flex flex-col gap-3">
            <div className="flex flex-col sm:flex-row gap-3 sm:items-center">
              <div className="relative flex-1 max-w-md">
                <Search className="absolute left-4 top-1/2 -translate-y-1/2 w-4 h-4 text-[#8C7B6B]" />
                <input
                  data-testid="product-search-input"
                  type="text"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search peptides… e.g. BPC-157"
                  className="w-full bg-white border border-[#DDD7CF] rounded-full pl-11 pr-4 py-2.5 text-sm text-[#1A1A1A] placeholder-[#6E675F]/60 focus:outline-none focus:border-[#8C7B6B] transition-colors"
                />
              </div>
              <div className="flex items-center gap-2">
                <span className="text-xs tracking-[0.15em] uppercase font-semibold text-[#6E675F] hidden sm:block">Sort</span>
                <Select value={sortBy} onValueChange={setSortBy}>
                  <SelectTrigger data-testid="product-sort-select" className="w-[190px] rounded-full bg-white border-[#DDD7CF] text-sm">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {Object.entries(SORTS).map(([k, s]) => (
                      <SelectItem key={k} value={k} data-testid={`sort-option-${k}`}>{s.label}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="flex gap-2 overflow-x-auto pb-1 -mb-1" data-testid="category-filter">
              {["All", ...CATEGORY_ORDER].map((c) => (
                <button
                  key={c}
                  data-testid={`category-filter-${slug(c)}`}
                  onClick={() => setCategory(c)}
                  className={`shrink-0 text-xs tracking-[0.12em] uppercase font-semibold px-4 py-2 rounded-full border transition-colors duration-300 ${
                    category === c
                      ? "bg-[#1A1A1A] text-[#F7F5F2] border-[#1A1A1A]"
                      : "bg-transparent text-[#6E675F] border-[#DDD7CF] hover:border-[#8C7B6B] hover:text-[#1A1A1A]"
                  }`}
                >
                  {c}{counts[c] ? ` · ${counts[c]}` : ""}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="max-w-7xl mx-auto px-6 lg:px-8 pt-12 pb-8">
          {loading ? (
            <div className="flex justify-center py-24">
              <div className="w-8 h-8 border-2 border-[#8C7B6B] border-t-transparent rounded-full animate-spin" />
            </div>
          ) : filtered.length === 0 ? (
            <div className="text-center py-24">
              <p className="text-[#1A1A1A] font-medium" data-testid="no-products-message">No products match "{query}"</p>
              <button onClick={() => { setQuery(""); setCategory("All"); }} data-testid="clear-search-button" className="mt-4 text-xs tracking-[0.2em] uppercase font-semibold text-[#8C7B6B] hover:text-[#75665A]">
                Clear search
              </button>
            </div>
          ) : (
            <>
              {searching && (
                <p className="text-sm text-[#6E675F] mb-8" data-testid="search-results-count">
                  {filtered.length} result{filtered.length === 1 ? "" : "s"} for "{query.trim()}"
                </p>
              )}
              {grouped.map(([cat, prods]) => (
                <CategorySection key={cat} category={cat} products={prods} onAdd={handleAdd} />
              ))}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
