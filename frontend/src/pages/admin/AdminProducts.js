import { useState, useEffect, useCallback } from "react";
import { toast } from "sonner";
import { Plus, Pencil, Trash2 } from "lucide-react";
import api from "../../lib/api";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../../components/ui/table";
import { Button } from "../../components/ui/button";
import { Input } from "../../components/ui/input";
import { Textarea } from "../../components/ui/textarea";
import { Label } from "../../components/ui/label";
import { Switch } from "../../components/ui/switch";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter,
} from "../../components/ui/dialog";

const EMPTY = { name: "", category: "", dosage: "", price: "", image_url: "", description: "", in_stock: true, featured: false };

export const AdminProducts = () => {
  const [products, setProducts] = useState([]);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(null);
  const [form, setForm] = useState(EMPTY);
  const [saving, setSaving] = useState(false);

  const load = useCallback(() => {
    api.get("/products").then(({ data }) => setProducts(data)).catch(() => {});
  }, []);

  useEffect(() => { load(); }, [load]);

  const openCreate = () => { setEditing(null); setForm(EMPTY); setOpen(true); };
  const openEdit = (p) => {
    setEditing(p);
    setForm({ name: p.name, category: p.category, dosage: p.dosage, price: String(p.price), image_url: p.image_url, description: p.description, in_stock: p.in_stock, featured: !!p.featured });
    setOpen(true);
  };

  const save = async () => {
    if (!form.name || !form.category || !form.price || !form.image_url) {
      toast.error("Name, category, price and image URL are required");
      return;
    }
    setSaving(true);
    const payload = { ...form, price: parseFloat(form.price) };
    try {
      if (editing) {
        await api.put(`/admin/products/${editing.id}`, payload);
        toast.success("Product updated");
      } else {
        await api.post("/admin/products", payload);
        toast.success("Product created");
      }
      setOpen(false);
      load();
    } catch {
      toast.error("Failed to save product");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (p) => {
    if (!window.confirm(`Delete ${p.name}?`)) return;
    try {
      await api.delete(`/admin/products/${p.id}`);
      toast.success("Product deleted");
      load();
    } catch {
      toast.error("Failed to delete product");
    }
  };

  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));

  return (
    <div>
      <div className="flex justify-end mb-6">
        <Button data-testid="admin-add-product-button" onClick={openCreate} className="bg-[#8C7B6B] text-[#1A1A1A] hover:bg-[#75665A]">
          <Plus className="w-4 h-4 mr-1" /> Add Product
        </Button>
      </div>

      <div className="border border-[#DDD7CF] rounded-lg bg-white overflow-x-auto">
        <Table data-testid="admin-products-table">
          <TableHeader>
            <TableRow>
              <TableHead>Product</TableHead>
              <TableHead>Category</TableHead>
              <TableHead>Dosage</TableHead>
              <TableHead>Price</TableHead>
              <TableHead>Stock</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {products.map((p) => (
              <TableRow key={p.id} data-testid={`admin-product-row-${p.id}`}>
                <TableCell>
                  <div className="flex items-center gap-3">
                    <img src={p.image_url} alt={p.name} className="w-10 h-10 rounded object-cover" />
                    <span className="font-medium">{p.name}</span>
                  </div>
                </TableCell>
                <TableCell className="text-[#6E675F]">{p.category}</TableCell>
                <TableCell className="text-[#6E675F]">{p.dosage}</TableCell>
                <TableCell className="font-medium">${p.price.toFixed(2)}</TableCell>
                <TableCell>
                  <span className={`text-xs font-semibold px-2 py-1 rounded-full ${p.in_stock ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-800"}`}>
                    {p.in_stock ? "In Stock" : "Out of Stock"}
                  </span>
                </TableCell>
                <TableCell className="text-right">
                  <div className="flex justify-end gap-2">
                    <Button size="sm" variant="outline" data-testid={`admin-edit-product-${p.id}`} onClick={() => openEdit(p)}>
                      <Pencil className="w-4 h-4" />
                    </Button>
                    <Button size="sm" variant="outline" data-testid={`admin-delete-product-${p.id}`} onClick={() => remove(p)} className="text-red-700 border-red-200 hover:bg-red-50">
                      <Trash2 className="w-4 h-4" />
                    </Button>
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-lg" data-testid="admin-product-dialog">
          <DialogHeader>
            <DialogTitle className="font-display text-lg uppercase tracking-wide">{editing ? "Edit Product" : "Add Product"}</DialogTitle>
          </DialogHeader>
          <div className="grid gap-4 py-2">
            <div className="grid grid-cols-2 gap-4">
              <div>
                <Label htmlFor="p-name">Name</Label>
                <Input id="p-name" data-testid="product-form-name" value={form.name} onChange={set("name")} className="mt-1" />
              </div>
              <div>
                <Label htmlFor="p-category">Category</Label>
                <Input id="p-category" data-testid="product-form-category" value={form.category} onChange={set("category")} className="mt-1" placeholder="e.g. Recovery" />
              </div>
            </div>
            <div className="grid grid-cols-2 gap-4">
              <div>
                <Label htmlFor="p-dosage">Dosage</Label>
                <Input id="p-dosage" data-testid="product-form-dosage" value={form.dosage} onChange={set("dosage")} className="mt-1" placeholder="e.g. 5mg" />
              </div>
              <div>
                <Label htmlFor="p-price">Price (CAD)</Label>
                <Input id="p-price" data-testid="product-form-price" type="number" step="0.01" value={form.price} onChange={set("price")} className="mt-1" />
              </div>
            </div>
            <div>
              <Label htmlFor="p-image">Image URL</Label>
              <Input id="p-image" data-testid="product-form-image" value={form.image_url} onChange={set("image_url")} className="mt-1" />
            </div>
            <div>
              <Label htmlFor="p-desc">Description</Label>
              <Textarea id="p-desc" data-testid="product-form-description" value={form.description} onChange={set("description")} className="mt-1" rows={3} />
            </div>
            <div className="flex items-center gap-6">
              <div className="flex items-center gap-3">
                <Switch id="p-stock" data-testid="product-form-instock" checked={form.in_stock} onCheckedChange={(v) => setForm((f) => ({ ...f, in_stock: v }))} />
                <Label htmlFor="p-stock">In Stock</Label>
              </div>
              <div className="flex items-center gap-3">
                <Switch id="p-featured" data-testid="product-form-featured" checked={form.featured} onCheckedChange={(v) => setForm((f) => ({ ...f, featured: v }))} />
                <Label htmlFor="p-featured">Best Seller</Label>
              </div>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)}>Cancel</Button>
            <Button data-testid="product-form-save-button" onClick={save} disabled={saving} className="bg-[#8C7B6B] text-[#1A1A1A] hover:bg-[#75665A]">
              {saving ? "Saving…" : "Save Product"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
};
