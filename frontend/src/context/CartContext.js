import { createContext, useContext, useState, useEffect, useCallback, useMemo } from "react";
import api from "../lib/api";

const CartContext = createContext(null);

export const lineDiscountPercent = (item, defaultTiers) => {
  const tiers = item.volume_tiers?.length ? item.volume_tiers : defaultTiers || [];
  const applicable = tiers.filter((t) => item.quantity >= t.min_qty);
  if (!applicable.length) return 0;
  return applicable.reduce((m, t) => (t.min_qty > m.min_qty ? t : m)).percent;
};

export function CartProvider({ children }) {
  const [items, setItems] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem("cart") || "[]");
    } catch {
      return [];
    }
  });
  const [tiers, setTiers] = useState([]);
  const [shipCfg, setShipCfg] = useState({ threshold: 300, fee: 20 });

  useEffect(() => {
    localStorage.setItem("cart", JSON.stringify(items));
  }, [items]);

  useEffect(() => {
    api.get("/settings").then(({ data }) => {
      setTiers(data.volume_discounts || []);
      setShipCfg({
        threshold: data.free_shipping_threshold ?? 300,
        fee: data.shipping_fee ?? 20,
      });
    }).catch(() => {});
  }, []);

  const addItem = useCallback((product, quantity = 1) => {
    setItems((prev) => {
      const existing = prev.find((i) => i.product_id === product.id);
      if (existing) {
        return prev.map((i) =>
          i.product_id === product.id ? { ...i, quantity: i.quantity + quantity } : i
        );
      }
      return [...prev, {
        product_id: product.id, name: product.name, dosage: product.dosage,
        price: product.price, image_url: product.image_url, quantity,
        volume_tiers: product.volume_tiers || [],
      }];
    });
  }, []);

  const removeItem = useCallback((productId) => {
    setItems((prev) => prev.filter((i) => i.product_id !== productId));
  }, []);

  const updateQuantity = useCallback((productId, quantity) => {
    if (quantity < 1) return removeItem(productId);
    setItems((prev) => prev.map((i) => (i.product_id === productId ? { ...i, quantity } : i)));
  }, [removeItem]);

  const clearCart = useCallback(() => setItems([]), []);

  const subtotal = useMemo(() => items.reduce((sum, i) => sum + i.price * i.quantity, 0), [items]);
  const count = useMemo(() => items.reduce((sum, i) => sum + i.quantity, 0), [items]);

  const pricing = useMemo(() => {
    let discountAmount = 0;
    for (const it of items) {
      const pct = lineDiscountPercent(it, tiers);
      if (pct > 0) discountAmount += +(it.price * it.quantity * pct / 100).toFixed(2);
    }
    discountAmount = +discountAmount.toFixed(2);
    const merch = +(subtotal - discountAmount).toFixed(2);
    const ship = items.length > 0 && merch < shipCfg.threshold ? shipCfg.fee : 0;
    return {
      discountAmount,
      merchTotal: merch,
      shipping: ship,
      total: +(merch + ship).toFixed(2),
      amountToFreeShip: ship > 0 ? +(shipCfg.threshold - merch).toFixed(2) : 0,
      freeShipThreshold: shipCfg.threshold,
    };
  }, [tiers, items, subtotal, shipCfg]);

  const value = useMemo(
    () => ({ items, addItem, updateQuantity, removeItem, clearCart, subtotal, count, tiers, ...pricing }),
    [items, addItem, updateQuantity, removeItem, clearCart, subtotal, count, tiers, pricing]
  );

  return <CartContext.Provider value={value}>{children}</CartContext.Provider>;
}

export const useCart = () => useContext(CartContext);
