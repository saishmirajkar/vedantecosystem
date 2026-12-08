import QRCode from "qrcode";
import { useEffect, useState } from "react";

export function Qr({ value, size = 180 }: { value: string; size?: number }) {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    QRCode.toDataURL(value, { width: size, margin: 1 }).then((u) => live && setSrc(u)).catch(() => setSrc(null));
    return () => { live = false; };
  }, [value, size]);
  return src ? <img src={src} width={size} height={size} alt="Entry QR code" className="rounded border border-slate-200" /> : null;
}
