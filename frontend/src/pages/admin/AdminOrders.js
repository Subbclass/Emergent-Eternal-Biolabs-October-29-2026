import { useState, useEffect, useCallback } from "react";
import { toast } from "sonner";
import { CheckCircle2, Truck, XCircle, PackageCheck } from "lucide-react";
import api from "../../lib/api";
import { StatusBadge } from "../../components/StatusBadge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../../components/ui/table";
import { Button } from "../../components/ui/button";

const FILTERS = ["pending", "verified", "shipped", "completed", "cancelled", "all"];

export const AdminOrders = () => {
  const [orders, setOrders] = useState([]);
  const [filter, setFilter] = useState("pending");
  const [loading, setLoading] = useState(true);

  const load = useCallback(() => {
    setLoading(true);
    api.get("/admin/orders", { params: filter !== "all" ? { status: filter } : {} })
      .then(({ data }) => setOrders(data))
      .catch(() => toast.error("Failed to load orders"))
      .finally(() => setLoading(false));
  }, [filter]);

  useEffect(() => { load(); }, [load]);

  const updateStatus = async (orderId, status) => {
    try {
      await api.put(`/admin/orders/${orderId}/status`, { status });
      toast.success(`Order marked as ${status}`);
      load();
    } catch {
      toast.error("Failed to update order");
    }
  };

  return (
    <div>
      {filter === "pending" && (
        <div className="border border-[#D4AF37] bg-[#F2EBD9]/50 rounded-lg p-4 mb-6 text-sm text-[#1A1A1A]" data-testid="admin-pending-hint">
          <strong>Verification:</strong> match the incoming e-Transfer's <strong>exact dollar amount</strong> and <strong>sender email</strong> against the highlighted values below, then click Verify.
        </div>
      )}

      <div className="flex flex-wrap gap-2 mb-6">
        {FILTERS.map((f) => (
          <button
            key={f}
            data-testid={`admin-orders-filter-${f}`}
            onClick={() => setFilter(f)}
            className={`text-xs tracking-[0.1em] uppercase font-semibold px-4 py-2 rounded-full border transition-colors ${
              filter === f ? "bg-[#1A1A1A] text-white border-[#1A1A1A]" : "text-[#666660] border-[#E0E0D8] hover:border-[#D4AF37]"
            }`}
          >
            {f}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="flex justify-center py-20">
          <div className="w-8 h-8 border-2 border-[#D4AF37] border-t-transparent rounded-full animate-spin" />
        </div>
      ) : orders.length === 0 ? (
        <p className="text-center text-[#666660] py-20" data-testid="admin-no-orders">No {filter !== "all" ? filter : ""} orders.</p>
      ) : (
        <div className="border border-[#E0E0D8] rounded-lg bg-white overflow-x-auto">
          <Table data-testid="admin-orders-table">
            <TableHeader>
              <TableRow>
                <TableHead>Order</TableHead>
                <TableHead>Date</TableHead>
                <TableHead>Match Sender Email</TableHead>
                <TableHead>Match Amount</TableHead>
                <TableHead>Items</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {orders.map((o) => (
                <TableRow key={o.id} data-testid={`admin-order-row-${o.order_number}`}>
                  <TableCell className="font-medium">{o.order_number}</TableCell>
                  <TableCell className="text-[#666660]">{new Date(o.created_at).toLocaleDateString()}</TableCell>
                  <TableCell>
                    <span className={o.status === "pending" ? "font-semibold bg-[#F2EBD9] px-2 py-1 rounded" : ""} data-testid={`admin-order-email-${o.order_number}`}>
                      {o.email}
                    </span>
                  </TableCell>
                  <TableCell>
                    <span className={o.status === "pending" ? "font-bold text-[#8A6D1A] bg-[#F2EBD9] px-2 py-1 rounded" : "font-medium"} data-testid={`admin-order-amount-${o.order_number}`}>
                      ${o.total.toFixed(2)}
                    </span>
                  </TableCell>
                  <TableCell className="text-[#666660] max-w-[200px] truncate">
                    {o.items.map((i) => `${i.name} ×${i.quantity}`).join(", ")}
                  </TableCell>
                  <TableCell><StatusBadge status={o.status} /></TableCell>
                  <TableCell className="text-right">
                    <div className="flex justify-end gap-2">
                      {o.status === "pending" && (
                        <>
                          <Button size="sm" data-testid={`admin-verify-order-button-${o.order_number}`} onClick={() => updateStatus(o.id, "verified")} className="bg-[#D4AF37] text-[#1A1A1A] hover:bg-[#C5A028]">
                            <CheckCircle2 className="w-4 h-4 mr-1" /> Verify
                          </Button>
                          <Button size="sm" variant="outline" data-testid={`admin-cancel-order-button-${o.order_number}`} onClick={() => updateStatus(o.id, "cancelled")} className="text-red-700 border-red-200 hover:bg-red-50">
                            <XCircle className="w-4 h-4" />
                          </Button>
                        </>
                      )}
                      {o.status === "verified" && (
                        <Button size="sm" variant="outline" data-testid={`admin-ship-order-button-${o.order_number}`} onClick={() => updateStatus(o.id, "shipped")}>
                          <Truck className="w-4 h-4 mr-1" /> Ship
                        </Button>
                      )}
                      {o.status === "shipped" && (
                        <Button size="sm" variant="outline" data-testid={`admin-complete-order-button-${o.order_number}`} onClick={() => updateStatus(o.id, "completed")}>
                          <PackageCheck className="w-4 h-4 mr-1" /> Complete
                        </Button>
                      )}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  );
};
