import { useState, useEffect, useCallback, useRef } from "react";
import { toast } from "sonner";
import { Upload, Trash2, Search, FileText, FlaskConical, Link2 } from "lucide-react";
import api from "../../lib/api";
import { Input } from "../../components/ui/input";
import { Label } from "../../components/ui/label";
import { Button } from "../../components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../../components/ui/table";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from "../../components/ui/dialog";
import { AdminCoaArchive, CoaMetaFields, metaFromProduct } from "./AdminCoaArchive";

// Each upload/link ADDS a certificate to the product's archive; the newest test date becomes the active CoA.
export const AdminLabResults = () => {
  const [products, setProducts] = useState([]);
  const [archives, setArchives] = useState({});
  const [search, setSearch] = useState("");
  const [pending, setPending] = useState(null); // { product, file } | { product, link: true }
  const [meta, setMeta] = useState(metaFromProduct(null));
  const [linkUrl, setLinkUrl] = useState("");
  const [saving, setSaving] = useState(false);
  const fileRef = useRef(null);
  const targetRef = useRef(null);

  const load = useCallback(() => {
    api.get("/products").then(({ data }) => setProducts(data)).catch(() => {});
    api.get("/lab-results").then(({ data }) => setArchives(Object.fromEntries(data.map((r) => [r.id, r.archive || []])))).catch(() => {});
  }, []);

  useEffect(() => { load(); }, [load]);

  const pick = (p) => {
    targetRef.current = p;
    fileRef.current?.click();
  };

  const handleFile = (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    const p = targetRef.current;
    if (!file || !p) return;
    setMeta(metaFromProduct(p));
    setPending({ product: p, file });
  };

  const openLink = (p) => {
    setMeta(metaFromProduct(p));
    setLinkUrl("");
    setPending({ product: p, link: true });
  };

  const submit = async () => {
    const { product: p, file, link } = pending;
    setSaving(true);
    try {
      if (link) {
        await api.put(`/admin/products/${p.id}/lab-result-link`, { url: linkUrl.trim(), ...meta });
      } else {
        const fd = new FormData();
        fd.append("file", file);
        Object.entries(meta).forEach(([k, v]) => v && fd.append(k, v));
        await api.post(`/admin/products/${p.id}/lab-result`, fd, { headers: { "Content-Type": "multipart/form-data" } });
      }
      toast.success(`Certificate added to the ${p.name} ${p.dosage} archive`);
      setPending(null);
      load();
    } catch (err) {
      toast.error(err.response?.data?.detail || "Could not add certificate");
    } finally {
      setSaving(false);
    }
  };

  const removeAll = async (p) => {
    const n = archives[p.id]?.length || 1;
    if (!window.confirm(`Remove all ${n} certificate(s) for ${p.name} ${p.dosage}? The product will show "Lab results available on request".`)) return;
    try {
      await api.delete(`/admin/products/${p.id}/lab-result`);
      toast.success("Lab results removed");
      load();
    } catch {
      toast.error("Failed to remove lab results");
    }
  };

  const q = search.trim().toLowerCase();
  const visible = q ? products.filter((p) => `${p.name} ${p.dosage} ${p.category}`.toLowerCase().includes(q)) : products;
  const withLab = products.filter((p) => p.lab_result_url).length;

  return (
    <div>
      <div className="flex flex-col sm:flex-row gap-3 sm:items-center mb-6">
        <div className="relative flex-1 max-w-sm">
          <Search className="w-4 h-4 text-[#8C7B6B] absolute left-3 top-1/2 -translate-y-1/2" />
          <Input data-testid="admin-lab-search-input" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search product, dosage or category…" className="pl-9" />
        </div>
        <p className="text-sm text-[#6E675F] sm:ml-auto" data-testid="admin-lab-count">
          <strong className="text-[#1A1A1A]">{withLab}</strong> of {products.length} products have lab results. Every upload is archived by test date; the newest is shown first.
        </p>
      </div>

      <input ref={fileRef} type="file" accept=".pdf,image/*" className="hidden" data-testid="admin-lab-file-input" onChange={handleFile} />

      <div className="border border-[#DDD7CF] rounded-lg bg-white overflow-x-auto">
        <Table data-testid="admin-lab-results-table">
          <TableHeader>
            <TableRow>
              <TableHead>Product</TableHead>
              <TableHead>Active CoA &amp; archive</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {visible.length === 0 && (
              <TableRow>
                <TableCell colSpan={3} className="text-center text-[#6E675F] py-10" data-testid="admin-lab-no-match">No products match.</TableCell>
              </TableRow>
            )}
            {visible.map((p) => (
              <TableRow key={p.id} data-testid={`admin-lab-row-${p.id}`}>
                <TableCell className="align-top">
                  <div className="flex items-center gap-3">
                    <img src={p.image_url} alt={p.name} className="w-10 h-10 rounded object-cover" />
                    <span className="font-medium">{p.name} <span className="text-[#6E675F] font-normal">{p.dosage}</span></span>
                  </div>
                </TableCell>
                <TableCell className="align-top min-w-[320px]">
                  {p.lab_result_url ? (
                    <>
                      <div className="flex items-center gap-2 flex-wrap">
                        <a href={p.lab_result_url} target="_blank" rel="noopener noreferrer" data-testid={`admin-lab-view-${p.id}`}
                          className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#2D6A4F] bg-emerald-50 border border-emerald-200 rounded-none px-3 py-1 hover:bg-emerald-100 transition-colors">
                          <FileText className="w-3.5 h-3.5" /> View active report
                        </a>
                        <span className="text-[10px] uppercase tracking-wide font-semibold text-[#6E675F]" data-testid={`admin-lab-source-${p.id}`}>
                          {p.lab_result_url.startsWith("http") ? "External link" : "Uploaded file"} · {archives[p.id]?.length || 1} in archive
                        </span>
                      </div>
                      <AdminCoaArchive product={p} archive={archives[p.id]} onChanged={load} />
                    </>
                  ) : (
                    <span className="inline-flex items-center gap-1.5 text-xs text-[#6E675F]" data-testid={`admin-lab-missing-${p.id}`}>
                      <FlaskConical className="w-3.5 h-3.5" /> Not uploaded
                    </span>
                  )}
                </TableCell>
                <TableCell className="text-right align-top">
                  <div className="flex justify-end gap-2">
                    <Button size="sm" variant="outline" data-testid={`admin-lab-upload-${p.id}`} onClick={() => pick(p)}>
                      <Upload className="w-4 h-4 mr-1" /> {p.lab_result_url ? "Add new" : "Upload"}
                    </Button>
                    <Button size="sm" variant="outline" data-testid={`admin-lab-link-${p.id}`} onClick={() => openLink(p)} title="Add a third-party certificate URL">
                      <Link2 className="w-4 h-4 mr-1" /> Link
                    </Button>
                    {p.lab_result_url && (
                      <Button size="sm" variant="outline" data-testid={`admin-lab-remove-${p.id}`} onClick={() => removeAll(p)} className="text-red-700 border-red-200 hover:bg-red-50" title="Remove all certificates">
                        <Trash2 className="w-4 h-4" />
                      </Button>
                    )}
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      <Dialog open={!!pending} onOpenChange={(open) => !open && setPending(null)}>
        <DialogContent data-testid="admin-lab-add-dialog" className="max-w-md">
          <DialogHeader>
            <DialogTitle className="font-display uppercase tracking-wide">{pending?.link ? "Link certificate" : "Add certificate"}</DialogTitle>
            <DialogDescription>
              {pending?.product?.name} {pending?.product?.dosage}
              {pending?.file ? ` — ${pending.file.name}` : ""}. It joins the archive and, if its test date is the most recent, becomes the active CoA.
            </DialogDescription>
          </DialogHeader>
          {pending?.link && (
            <div>
              <Label htmlFor="admin-lab-link-input">Certificate URL</Label>
              <Input id="admin-lab-link-input" data-testid="admin-lab-link-input" value={linkUrl} onChange={(e) => setLinkUrl(e.target.value)} placeholder="https://janoshik.com/tests/..." className="mt-1" />
            </div>
          )}
          <CoaMetaFields meta={meta} setMeta={setMeta} prefix="admin-lab-meta" />
          <DialogFooter>
            <Button variant="outline" onClick={() => setPending(null)}>Cancel</Button>
            <Button data-testid="admin-lab-add-save" onClick={submit} disabled={saving || (pending?.link && !linkUrl.trim())} className="bg-[#8C7B6B] text-white hover:bg-[#75665A]">
              {saving ? "Saving…" : pending?.link ? "Save link" : "Upload"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
};
