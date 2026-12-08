import type { EncodeHintType as EncodeHint } from "@zxing/library";
import { isGeneratedInventoryBarcode } from "./barcode-camera";

const DOTS_PER_MM = 8;
const PRINTHEAD_WIDTH_MM = 80;
const QR_QUIET_ZONE_MODULES = 4;
// A version 1 code has 21 modules. Two dots per module give a 7.25 mm square.
const QR_SIZE_DOTS = (21 + 2 * QR_QUIET_ZONE_MODULES) * 2;

export type InventoryLabelLayout = {
  width: number;
  height: number;
  faceLeft: number;
  faceTop: number;
  faceOrientation: "landscape" | "portrait";
};

function faceSize(orientation: InventoryLabelLayout["faceOrientation"]) {
  return orientation === "landscape" ? [20, 10] : [10, 20];
}

export function validateInventoryLabelLayout(
  layout: InventoryLabelLayout,
): boolean {
  const { width, height, faceLeft, faceTop, faceOrientation } = layout;
  if (
    ![width, height, faceLeft, faceTop].every(Number.isFinite) ||
    width < 20 ||
    width > 82 ||
    height < 15 ||
    height > 300 ||
    faceLeft < 0 ||
    faceTop < 0 ||
    (faceOrientation !== "landscape" && faceOrientation !== "portrait")
  ) {
    return false;
  }
  const [faceWidth, faceHeight] = faceSize(faceOrientation);
  const qrRight =
    Math.round(faceLeft * DOTS_PER_MM) +
    (faceWidth * DOTS_PER_MM + QR_SIZE_DOTS) / 2;
  return (
    faceLeft + faceWidth <= width &&
    faceTop + faceHeight <= height &&
    qrRight <= PRINTHEAD_WIDTH_MM * DOTS_PER_MM
  );
}

export async function rasterizeInventoryLabel(
  barcode: string,
  layout: InventoryLabelLayout,
) {
  if (!isGeneratedInventoryBarcode(barcode)) {
    throw new Error("Only generated inventory barcodes can be printed.");
  }
  if (!validateInventoryLabelLayout(layout)) {
    throw new Error("The printable face must fit inside the label.");
  }
  const { BarcodeFormat, BitMatrix, EncodeHintType, QRCodeWriter } =
    await import("@zxing/library");
  const qr = new QRCodeWriter().encode(
    barcode,
    BarcodeFormat.QR_CODE,
    QR_SIZE_DOTS,
    QR_SIZE_DOTS,
    new Map<EncodeHint, string | number>([
      [EncodeHintType.ERROR_CORRECTION, "M"],
      [EncodeHintType.MARGIN, QR_QUIET_ZONE_MODULES],
      [EncodeHintType.QR_VERSION, 1],
    ]),
  );
  const width = Math.round(
    Math.min(layout.width, PRINTHEAD_WIDTH_MM) * DOTS_PER_MM,
  );
  const height = Math.round(layout.height * DOTS_PER_MM);
  const [faceWidth, faceHeight] = faceSize(layout.faceOrientation);
  const left =
    Math.round(layout.faceLeft * DOTS_PER_MM) +
    (faceWidth * DOTS_PER_MM - QR_SIZE_DOTS) / 2;
  const top =
    Math.round(layout.faceTop * DOTS_PER_MM) +
    (faceHeight * DOTS_PER_MM - QR_SIZE_DOTS) / 2;
  const raster = new BitMatrix(width, height);
  for (let y = 0; y < QR_SIZE_DOTS; y++) {
    for (let x = 0; x < QR_SIZE_DOTS; x++) {
      if (qr.get(x, y)) raster.set(left + x, top + y);
    }
  }
  return raster;
}

export async function renderInventoryLabel(
  barcode: string,
  layout: InventoryLabelLayout,
): Promise<HTMLCanvasElement> {
  const raster = await rasterizeInventoryLabel(barcode, layout);
  const canvas = document.createElement("canvas");
  canvas.width = raster.getWidth();
  canvas.height = raster.getHeight();
  const context = canvas.getContext("2d", { alpha: false });
  if (!context) throw new Error("The label canvas is unavailable.");
  context.fillStyle = "#fff";
  context.fillRect(0, 0, canvas.width, canvas.height);
  const inkBounds = raster.getEnclosingRectangle();
  if (inkBounds) {
    const [left, top, width, height] = inkBounds;
    context.fillStyle = "#000";
    for (let y = top; y < top + height; y++) {
      for (let x = left; x < left + width; x++) {
        if (raster.get(x, y)) context.fillRect(x, y, 1, 1);
      }
    }
  }
  return canvas;
}
