import { useState } from "react";
import { toast } from "sonner";
import { Pencil, Trash2, FileText, Link2 } from "lucide-react";
import api from "../../lib/api";
import { Input } from "../../components/ui/input";
import { Label } from "../../components/ui/label";
import { Button } from "../../components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from "../../components/ui/dialog";
import { NewestTag, formatCoaDate } from "../../components/CoaArchiveList";

const today = () => new Date().toISOString().slice(0, 10);

// Shared metadata fields for adding (upload/link) and editing a certificate.
export const CoaMetaFields = ({ meta, setMeta, prefix }) => {
  const set = (k) => (e) => setMeta((m) => ({ ...m, [k]: e.target.value }));
  return (
    <div className="grid grid-cols-2 gap-3">
      <div>
        <Label htmlFor={`${prefix}-date`}>Test date</Label>
        <Input id={`${prefix}-date`} type="date" value={meta.test_date} onChange={set("test_date")} data-testid={`${prefix}-test-date`} className="mt-1" />
      </div>
      <div>
        <Label htmlFor={`${prefix}-lot`}>Lot number</Label>
        <Input id={`${prefix}-lot`} value={meta.lot_number} onChange={set("lot_number")} placeholder="e.g. EB-2411-07" data-testid={`${prefix}-lot`} className="mt-1" />
      </div>
      <div>
        <Label htmlFor={`${prefix}-lab`}>Tested by</Label>
        <Input id={`${prefix}-lab`} value={meta.lab} onChange={set("lab")} placeholder="e.g. Janoshik" data-testid={`${prefix}-lab`} className="mt-1" />
      </div>
      <div>
        <Label htmlFor={`${prefix}-purity`}>Purity</Label>
        <Input id={`${prefix}-purity`} value={meta.purity} onChange={set("purity")} placeholder="e.g. 99.4%" data-testid={`${prefix}-purity`} className="mt-1" />
      </div>
    </div>
  );
};

export const metaFromProduct = (p) => ({ test_date: today(), lot_number: "", lab: p?.coa_lab || "", purity: "" });

function EditCoaDialog({ record, onClose, onSaved }) {
  const [meta, setMeta] = useState({ test_date: record.test_date, lot_number: record.lot_number || "", lab: record.lab || "", purity: record.purity || "" });
  const [saving, setSaving] = useState(false);
  const save = async () => {
    setSaving(true);
    try {
      await api.patch(`/admin/coa/${record.id}`, meta);
      toast.success("Certificate updated");
      onSaved();
    } catch (e) {
      toast.error(e.response?.data?.detail || "Could not update certificate");
    } finally {
      setSaving(false);
    }
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md" data-testid="coa-edit-dialog">
        <DialogHeader>
          <DialogTitle className="font-display uppercase tracking-wide">Edit certificate</DialogTitle>
          <DialogDescription>Changing the test date re-orders the archive; the newest date is what shoppers see first.</DialogDescription>
        </DialogHeader>
        <CoaMetaFields meta={meta} setMeta={setMeta} prefix="coa-edit" />
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button onClick={save} disabled={saving} data-testid="coa-edit-save" className="bg-[#8C7B6B] text-white hover:bg-[#75665A]">{saving ? "Saving…" : "Save"}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// Per-product archive rows inside the admin table (newest first) with edit/delete.
export const AdminCoaArchive = ({ product, archive, onChanged }) => {
  const [editing, setEditing] = useState(null);
  const remove = async (rec) => {
    if (!window.confirm(`Delete the ${formatCoaDate(rec.test_date)} certificate for ${product.name} ${product.dosage}?${rec.newest ? " The next most recent one becomes active." : ""}`)) return;
    try {
      await api.delete(`/admin/coa/${rec.id}`);
      toast.success("Certificate deleted");
      onChanged();
    } catch (e) {
      toast.error(e.response?.data?.detail || "Could not delete certificate");
    }
  };
  if (!archive?.length) return null;
  return (
    <ul className="mt-2 flex flex-col gap-1" data-testid={`admin-coa-archive-${product.id}`}>
      {archive.map((rec) => (
        <li key={rec.id} className="flex items-center gap-2 text-xs border border-[#EFEBE6] bg-[#FAF8F5] px-2.5 py-1.5" data-testid={`admin-coa-row-${rec.id}`}>
          {rec.source === "link" ? <Link2 className="w-3.5 h-3.5 text-[#8C7B6B] shrink-0" /> : <FileText className="w-3.5 h-3.5 text-[#8C7B6B] shrink-0" />}
          <a href={rec.url} target="_blank" rel="noopener noreferrer" className="font-semibold tabular-nums hover:underline" data-testid={`admin-coa-open-${rec.id}`}>{formatCoaDate(rec.test_date)}</a>
          {rec.lot_number && <span className="text-[#6E675F] truncate">Lot {rec.lot_number}</span>}
          {rec.purity && <span className="text-[#6E675F]">{rec.purity}</span>}
          {rec.lab && <span className="text-[#6E675F] hidden md:inline truncate">{rec.lab}</span>}
          {rec.newest && <NewestTag testid={`admin-coa-newest-${rec.id}`} />}
          <span className="ml-auto flex items-center gap-1">
            <button type="button" onClick={() => setEditing(rec)} className="p-1 text-[#6E675F] hover:text-[#1A1A1A]" aria-label="Edit certificate" data-testid={`admin-coa-edit-${rec.id}`}><Pencil className="w-3.5 h-3.5" /></button>
            <button type="button" onClick={() => remove(rec)} className="p-1 text-red-700 hover:text-red-900" aria-label="Delete certificate" data-testid={`admin-coa-delete-${rec.id}`}><Trash2 className="w-3.5 h-3.5" /></button>
          </span>
        </li>
      ))}
      {editing && <EditCoaDialog record={editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); onChanged(); }} />}
    </ul>
  );
};
