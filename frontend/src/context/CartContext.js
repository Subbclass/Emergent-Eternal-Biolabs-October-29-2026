import { createContext, useContext, useState, useEffect, useCallback, useMemo } from "react";
import api from "../lib/api";

const CartContext = createContext(null);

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

  const { discountPercent, discountAmount, shipping, total, nextTier, unitsToNextTier, amountToFreeShip } = useMemo(() => {
    const sorted = [...tiers].sort((a, b) => a.min_qty - b.min_qty);
    const applicable = sorted.filter((t) => count >= t.min_qty);
    const pct = applicable.length ? applicable[applicable.length - 1].percent : 0;
    const amt = +(subtotal * pct / 100).toFixed(2);
    const merch = +(subtotal - amt).toFixed(2);
    const ship = items.length > 0 && merch < shipCfg.threshold ? shipCfg.fee : 0;
    const next = sorted.find((t) => t.min_qty > count) || null;
    return {
      discountPercent: pct,
      discountAmount: amt,
      shipping: ship,
      total: +(merch + ship).toFixed(2),
      nextTier: next,
      unitsToNextTier: next ? next.min_qty - count : 0,
      amountToFreeShip: ship > 0 ? +(shipCfg.threshold - merch).toFixed(2) : 0,
    };
  }, [tiers, count, subtotal, items.length, shipCfg]);

  const value = useMemo(
    () => ({ items, addItem, updateQuantity, removeItem, clearCart, subtotal, count,
             discountPercent, discountAmount, shipping, total, nextTier, unitsToNextTier,
             amountToFreeShip, freeShipThreshold: shipCfg.threshold, tiers }),
    [items, addItem, updateQuantity, removeItem, clearCart, subtotal, count,
     discountPercent, discountAmount, shipping, total, nextTier, unitsToNextTier,
     amountToFreeShip, shipCfg.threshold, tiers]
  );

  return <CartContext.Provider value={value}>{children}</CartContext.Provider>;
}

export const useCart = () => useContext(CartContext);
