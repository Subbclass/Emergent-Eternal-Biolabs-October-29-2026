import { useState, useEffect, useMemo } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, Plus, Star, BadgeCheck, Search, ChevronDown, SlidersHorizontal, Boxes, Tag, Newspaper, ExternalLink } from "lucide-react";
import { toast } from "sonner";
import api from "../lib/api";
import { useCart } from "../context/CartContext";
import { StarRating } from "../components/StarRating";
import { Seo } from "../components/Seo";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "../components/ui/select";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger, SheetClose } from "../components/ui/sheet";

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
      <div className="relative bg-white rounded-lg overflow-hidden aspect-[4/3] mb-3 sm:mb-5 transition-all duration-300 group-hover:-translate-y-1 group-hover:shadow-[0_20px_50px_-20px_rgba(140,123,107,0.35)]">
        <img src={p.image_url} alt={p.name} className="w-full h-full object-cover" loading="lazy" />
        {p.featured && (
          <span className="absolute top-2 left-2 sm:top-3 sm:left-3 inline-flex items-center gap-1 bg-[#8C7B6B] text-white text-[8px] sm:text-[10px] tracking-[0.12em] uppercase font-semibold px-2 py-0.5 sm:px-2.5 sm:py-1 rounded-full" data-testid={`best-seller-badge-${p.id}`}>
            <Star className="w-2.5 h-2.5 sm:w-3 sm:h-3 fill-white" /> Best Seller
          </span>
        )}
        <span className="absolute top-2 right-2 sm:top-3 sm:right-3 inline-flex items-center gap-1 bg-white/90 backdrop-blur text-[#2D6A4F] text-[8px] sm:text-[10px] tracking-[0.1em] uppercase font-semibold px-1.5 py-0.5 sm:px-2.5 sm:py-1 rounded-full border border-[#DDD7CF]" data-testid={`lab-certified-badge-${p.id}`}>
          <BadgeCheck className="w-2.5 h-2.5 sm:w-3 sm:h-3" /> <span className="hidden sm:inline">Lab Certified</span>
        </span>
        {!p.in_stock && (
          <div className="absolute inset-0 bg-white/70 flex items-center justify-center">
            <span className="text-[10px] sm:text-xs tracking-[0.2em] uppercase font-semibold text-[#6E675F]">Out of Stock</span>
          </div>
        )}
      </div>
      <div className="flex items-start justify-between gap-2 sm:gap-4">
        <div className="min-w-0">
          <h3 className="font-product text-xs sm:text-base uppercase tracking-wider text-[#1A1A1A]">
            {p.name} <span className="normal-case text-[#6E675F] text-[10px] sm:text-xs">{p.dosage}</span>
          </h3>
          {p.rating_count > 0 && (
            <div className="mt-1"><StarRating value={p.rating_avg} size="w-3 h-3" showValue count={p.rating_count} /></div>
          )}
          <p className="text-sm sm:text-base text-[#1A1A1A] font-medium mt-1" data-testid={`product-price-${p.id}`}>
            ${p.price.toFixed(2)} <span className="text-[10px] sm:text-xs text-[#6E675F]">CAD</span>
          </p>
        </div>
        {p.in_stock && (
          <button
            data-testid={`add-to-cart-button-${p.id}`}
            onClick={(e) => onAdd(e, p)}
            className="shrink-0 w-8 h-8 sm:w-10 sm:h-10 rounded-full border border-[#DDD7CF] flex items-center justify-center hover:bg-[#8C7B6B] hover:border-[#8C7B6B] transition-colors duration-300"
            aria-label={`Add ${p.name} to cart`}
          >
            <Plus className="w-4 h-4 text-[#1A1A1A]" />
          </button>
        )}
      </div>
    </Link>
  );
}

function CategorySection({ category, products, onAdd, defaultOpen, forceOpen }) {
  const [open, setOpen] = useState(defaultOpen);
  const expanded = forceOpen || open;
  return (
    <section id={`cat-${slug(category)}`} className="scroll-mt-44 mb-10 lg:mb-20" data-testid={`category-section-${slug(category)}`}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        data-testid={`category-section-toggle-${slug(category)}`}
        className="w-full flex items-center gap-3 mb-5 sm:mb-8 text-left lg:pointer-events-none"
        aria-expanded={expanded}
      >
        <h2 className="font-display text-base sm:text-xl uppercase tracking-wide text-[#1A1A1A]">{category}</h2>
        <span className="text-xs font-semibold text-[#8C7B6B] shrink-0">{products.length} {products.length === 1 ? "product" : "products"}</span>
        <div className="flex-1 h-px bg-[#DDD7CF]" />
        <ChevronDown className={`w-5 h-5 text-[#8C7B6B] shrink-0 lg:hidden transition-transform duration-300 ${expanded ? "rotate-180" : ""}`} />
      </button>
      <div className={`${expanded ? "grid" : "hidden"} lg:grid grid-cols-2 lg:grid-cols-3 gap-x-4 gap-y-10 sm:gap-x-8 sm:gap-y-14`}>
        {products.map((p, i) => (
          <ProductCard key={p.id} p={p} i={i} onAdd={onAdd} />
        ))}
      </div>
    </section>
  );
}

const isNewStudy = (iso) => iso && Date.now() - new Date(iso).getTime() < 7 * 24 * 3600 * 1000;

function ResearchBulletin({ posts }) {
  if (!posts.length) return null;
  return (
    <section className="max-w-7xl mx-auto px-6 lg:px-8 pb-12 sm:pb-16" data-testid="research-bulletin-section">
      <div className="flex items-center gap-3 mb-6 sm:mb-8">
        <Newspaper className="w-5 h-5 text-[#8C7B6B] shrink-0" />
        <h2 className="font-display text-base sm:text-xl uppercase tracking-wide text-[#1A1A1A]">Research Bulletin</h2>
        <span className="text-xs font-semibold text-[#8C7B6B] shrink-0 hidden sm:inline">From the academic literature</span>
        <div className="flex-1 h-px bg-[#DDD7CF]" />
        <Link
          to="/research"
          data-testid="bulletin-view-all-link"
          className="text-xs tracking-[0.15em] uppercase font-semibold text-[#8C7B6B] hover:text-[#75665A] transition-colors shrink-0"
        >
          View all →
        </Link>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 sm:gap-6">
        {posts.slice(0, 6).map((p) => (
          <article key={p.id} className="border border-[#DDD7CF] rounded-lg bg-white p-5 sm:p-6 flex flex-col hover:border-[#8C7B6B] transition-colors" data-testid={`bulletin-card-${p.id}`}>
            <div className="flex items-center gap-2 flex-wrap">
              {isNewStudy(p.published_at) && (
                <span className="inline-flex text-[10px] tracking-[0.1em] uppercase font-bold bg-[#EAF2EC] text-[#2D6A4F] border border-[#2D6A4F]/25 rounded-full px-2.5 py-1" data-testid={`bulletin-new-tag-${p.id}`}>
                  New this week
                </span>
              )}
              {p.peptide && (
                <span className="inline-flex text-[10px] tracking-[0.1em] uppercase font-bold bg-[#EFEBE6] text-[#8C7B6B] rounded-full px-2.5 py-1">
                  {p.peptide}
                </span>
              )}
              <span className="text-[11px] text-[#6E675F] ml-auto">{p.journal}{p.year ? ` · ${p.year}` : ""}</span>
            </div>
            <h3 className="text-sm font-semibold text-[#1A1A1A] mt-3 leading-snug">{p.title}</h3>
            <p className="text-sm text-[#6E675F] mt-2 leading-relaxed flex-1">{p.summary}</p>
            <div className="mt-4 flex items-center gap-4 flex-wrap">
              {p.source_url && (
                <a
                  href={p.source_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  data-testid={`bulletin-card-link-${p.id}`}
                  className="inline-flex items-center gap-1.5 text-xs tracking-[0.15em] uppercase font-semibold text-[#8C7B6B] hover:text-[#75665A] transition-colors"
                >
                  Read the study <ExternalLink className="w-3.5 h-3.5" />
                </a>
              )}
              {p.shop_product_id && (
                <Link
                  to={`/product/${p.shop_product_id}`}
                  data-testid={`bulletin-shop-link-${p.id}`}
                  className="inline-flex items-center gap-1.5 bg-[#8C7B6B] text-white text-[11px] tracking-[0.12em] uppercase font-semibold px-4 py-2 rounded-full hover:bg-[#75665A] transition-colors"
                >
                  Shop {p.shop_product_name} <ArrowRight className="w-3.5 h-3.5" />
                </Link>
              )}
            </div>
          </article>
        ))}
      </div>
      <p className="text-[11px] text-[#6E675F] mt-4">
        Summaries reference published academic research. For informational purposes only — not medical or dosing guidance.
      </p>
    </section>
  );
}

export default function Home() {
  const [products, setProducts] = useState([]);
  const [category, setCategory] = useState("All");
  const [query, setQuery] = useState("");
  const [sortBy, setSortBy] = useState("featured");
  const [loading, setLoading] = useState(true);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [bestOpen, setBestOpen] = useState(true);
  const [bundlesVisible, setBundlesVisible] = useState(false);
  const [maxBundleSavings, setMaxBundleSavings] = useState(0);
  const [bulletinPosts, setBulletinPosts] = useState([]);
  const { addItem } = useCart();

  useEffect(() => {
    api.get("/products")
      .then(({ data }) => setProducts(data))
      .catch(() => toast.error("Failed to load products"))
      .finally(() => setLoading(false));
    api.get("/settings")
      .then(({ data }) => setBundlesVisible(!!data.bundles_visible))
      .catch(() => {});
    api.get("/bulletin")
      .then(({ data }) => setBulletinPosts(data))
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!bundlesVisible) return;
    api.get("/bundles")
      .then(({ data }) => setMaxBundleSavings(Math.max(0, ...data.map((b) => b.savings || 0), 0)))
      .catch(() => {});
  }, [bundlesVisible]);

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
  const filtersActive = category !== "All" || sortBy !== "featured";

  const categoryPills = (testPrefix = "category-filter") => (
    ["All", ...CATEGORY_ORDER].map((c) => (
      <button
        key={c}
        data-testid={`${testPrefix}-${slug(c)}`}
        onClick={() => setCategory(c)}
        className={`shrink-0 text-xs tracking-[0.12em] uppercase font-semibold px-4 py-2 rounded-full border transition-colors duration-300 ${
          category === c
            ? "bg-[#1A1A1A] text-[#F7F5F2] border-[#1A1A1A]"
            : "bg-transparent text-[#6E675F] border-[#DDD7CF] hover:border-[#8C7B6B] hover:text-[#1A1A1A]"
        }`}
      >
        {c}{counts[c] ? ` · ${counts[c]}` : ""}
      </button>
    ))
  );

  return (
    <div className="relative z-10">
      <Seo
        path="/"
        jsonLd={{
          "@context": "https://schema.org",
          "@graph": [
            {
              "@type": "Organization",
              name: "Eternal Biolabs",
              url: window.location.origin,
              logo: `${window.location.origin}/eb-logo.png`,
            },
            {
              "@type": "WebSite",
              name: "Eternal Biolabs",
              url: window.location.origin,
            },
          ],
        }}
      />
      <section className="max-w-7xl mx-auto px-6 lg:px-8 pt-14 sm:pt-20 pb-12 sm:pb-16">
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
        <section className="max-w-7xl mx-auto px-6 lg:px-8 pb-12 sm:pb-16" data-testid="best-sellers-section">
          <button
            type="button"
            onClick={() => setBestOpen((v) => !v)}
            data-testid="best-sellers-toggle"
            className="w-full flex items-center gap-3 mb-6 sm:mb-10 text-left lg:pointer-events-none"
            aria-expanded={bestOpen}
          >
            <Star className="w-5 h-5 text-[#8C7B6B] fill-[#8C7B6B] shrink-0" />
            <h2 className="font-display text-base sm:text-xl uppercase tracking-wide text-[#1A1A1A]">Best Sellers</h2>
            <div className="flex-1 h-px bg-[#DDD7CF]" />
            <ChevronDown className={`w-5 h-5 text-[#8C7B6B] shrink-0 lg:hidden transition-transform duration-300 ${bestOpen ? "rotate-180" : ""}`} />
          </button>
          <div className={`${bestOpen ? "grid" : "hidden"} lg:grid grid-cols-2 lg:grid-cols-4 gap-x-4 gap-y-10 sm:gap-x-8 sm:gap-y-14`} data-testid="best-sellers-grid">
            {bestSellers.slice(0, 8).map((p, i) => (
              <ProductCard key={p.id} p={p} i={i} onAdd={handleAdd} />
            ))}
          </div>
        </section>
      )}

      {!searching && category === "All" && bundlesVisible && (
        <section className="max-w-7xl mx-auto px-6 lg:px-8 pb-12 sm:pb-16" data-testid="bundles-banner">
          <Link
            to="/bundles"
            data-testid="bundles-banner-link"
            className="relative overflow-hidden rounded-lg border border-[#DDD7CF] bg-white px-6 py-7 sm:px-10 flex items-center gap-5 sm:gap-8 group hover:border-[#8C7B6B] transition-colors"
          >
            <div className="w-12 h-12 rounded-full bg-[#F6F1E7] border border-[#D4B36A]/40 flex items-center justify-center shrink-0">
              <Boxes className="w-6 h-6 text-[#8C7B6B]" />
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-3 flex-wrap">
                <h2 className="font-display text-base sm:text-xl uppercase tracking-wide text-[#1A1A1A]">Bundles</h2>
                {maxBundleSavings > 0 && (
                  <span data-testid="bundles-banner-savings" className="inline-flex items-center gap-1 bg-[#2D6A4F] text-white text-[10px] tracking-[0.15em] uppercase font-bold px-2.5 py-1 rounded-full">
                    <Tag className="w-3 h-3" /> Save up to ${maxBundleSavings.toFixed(2)}
                  </span>
                )}
              </div>
              <p className="text-sm text-[#6E675F] mt-1.5">
                Curated peptide stacks for recovery, longevity and performance — at exclusive bundle pricing.
              </p>
            </div>
            <span className="ml-auto hidden sm:inline-flex items-center gap-2 text-xs tracking-[0.2em] uppercase font-semibold text-[#8C7B6B] group-hover:translate-x-1 transition-transform">
              Shop Stacks <ArrowRight className="w-4 h-4" />
            </span>
          </Link>
        </section>
      )}

      {!searching && category === "All" && (
        <ResearchBulletin posts={bulletinPosts} />
      )}

      <div id="catalog" className="scroll-mt-20">
        {/* Sticky browse bar: search always; sort + pills on desktop only */}
        <div className="sticky top-16 z-30 bg-[#F7F5F2]/90 backdrop-blur-xl border-y border-[#DDD7CF]/60">
          <div className="max-w-7xl mx-auto px-6 lg:px-8 py-3 flex flex-col gap-3">
            <div className="flex gap-3 items-center">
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
              <div className="hidden lg:flex items-center gap-2">
                <span className="text-xs tracking-[0.15em] uppercase font-semibold text-[#6E675F]">Sort</span>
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
            <div className="hidden lg:flex gap-2 overflow-x-auto pb-1 -mb-1" data-testid="category-filter">
              {categoryPills()}
            </div>
          </div>
        </div>

        <div className="max-w-7xl mx-auto px-6 lg:px-8 pt-8 lg:pt-12 pb-8">
          {loading && (
            <div className="flex justify-center py-24">
              <div className="w-8 h-8 border-2 border-[#8C7B6B] border-t-transparent rounded-full animate-spin" />
            </div>
          )}
          {!loading && filtered.length === 0 && (
            <div className="text-center py-24">
              <p className="text-[#1A1A1A] font-medium" data-testid="no-products-message">No products match "{query}"</p>
              <button onClick={() => { setQuery(""); setCategory("All"); }} data-testid="clear-search-button" className="mt-4 text-xs tracking-[0.2em] uppercase font-semibold text-[#8C7B6B] hover:text-[#75665A]">
                Clear search
              </button>
            </div>
          )}
          {!loading && filtered.length > 0 && (
            <>
              {searching && (
                <p className="text-sm text-[#6E675F] mb-8" data-testid="search-results-count">
                  {filtered.length} result{filtered.length === 1 ? "" : "s"} for "{query.trim()}"
                </p>
              )}
              {grouped.map(([cat, prods], idx) => (
                <CategorySection
                  key={cat}
                  category={cat}
                  products={prods}
                  onAdd={handleAdd}
                  defaultOpen={idx === 0}
                  forceOpen={searching || category !== "All"}
                />
              ))}
            </>
          )}
        </div>
      </div>

      {/* Mobile bottom-sheet: Sort & Filter */}
      <Sheet open={sheetOpen} onOpenChange={setSheetOpen}>
        <SheetTrigger asChild>
          <button
            data-testid="mobile-filter-button"
            className="lg:hidden fixed bottom-5 left-1/2 -translate-x-1/2 z-40 inline-flex items-center gap-2 bg-[#1A1A1A] text-[#F7F5F2] text-xs tracking-[0.15em] uppercase font-semibold px-6 py-3.5 rounded-full shadow-[0_10px_30px_-10px_rgba(26,26,26,0.5)]"
          >
            <SlidersHorizontal className="w-4 h-4" /> Sort & Filter
            {filtersActive && <span className="w-2 h-2 rounded-full bg-[#D4B36A]" data-testid="mobile-filter-active-dot" />}
          </button>
        </SheetTrigger>
        <SheetContent side="bottom" className="rounded-t-2xl max-h-[80vh] overflow-y-auto bg-[#F7F5F2]" data-testid="mobile-filter-sheet">
          <SheetHeader className="text-left">
            <SheetTitle className="font-display text-base uppercase tracking-wide text-[#1A1A1A]">Sort & Filter</SheetTitle>
          </SheetHeader>
          <div className="mt-5">
            <p className="text-xs tracking-[0.2em] uppercase font-semibold text-[#6E675F] mb-3">Sort by</p>
            <div className="grid grid-cols-2 gap-2">
              {Object.entries(SORTS).map(([k, s]) => (
                <button
                  key={k}
                  data-testid={`mobile-sort-${k}`}
                  onClick={() => setSortBy(k)}
                  className={`text-xs font-semibold px-4 py-3 rounded-full border transition-colors ${
                    sortBy === k
                      ? "bg-[#1A1A1A] text-[#F7F5F2] border-[#1A1A1A]"
                      : "bg-white text-[#6E675F] border-[#DDD7CF]"
                  }`}
                >
                  {s.label}
                </button>
              ))}
            </div>
          </div>
          <div className="mt-6">
            <p className="text-xs tracking-[0.2em] uppercase font-semibold text-[#6E675F] mb-3">Category</p>
            <div className="flex flex-wrap gap-2">
              {categoryPills("mobile-category-filter")}
            </div>
          </div>
          <SheetClose asChild>
            <button
              data-testid="mobile-filter-apply"
              className="w-full mt-7 bg-[#8C7B6B] text-white text-xs tracking-[0.15em] uppercase font-semibold px-8 py-4 rounded-full"
            >
              Show {filtered.length} product{filtered.length === 1 ? "" : "s"}
            </button>
          </SheetClose>
        </SheetContent>
      </Sheet>
    </div>
  );
}
