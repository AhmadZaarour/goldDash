import { isGeneratedInventoryBarcode } from "./barcode-camera";

const DOTS_PER_MM = 8;
const PRINTHEAD_WIDTH_MM = 80;
const QUIET_ZONE_DOTS = 10;
// Code 93 uses nine dots for each of the 10 characters, guards and checksums,
// followed by a termination bar. One dot per module fits the 20 mm face.
const BARCODE_INK_DOTS = (10 + 4) * 9 + 1;
const BARCODE_WIDTH_DOTS = BARCODE_INK_DOTS + 2 * QUIET_ZONE_DOTS;
const BAR_HEIGHT_DOTS = 6 * DOTS_PER_MM;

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

function barcodeBounds(layout: InventoryLabelLayout) {
  const [faceWidth, faceHeight] = faceSize(layout.faceOrientation);
  const landscape = layout.faceOrientation === "landscape";
  const width = landscape ? BARCODE_WIDTH_DOTS : BAR_HEIGHT_DOTS;
  const height = landscape ? BAR_HEIGHT_DOTS : BARCODE_WIDTH_DOTS;
  return {
    width,
    left:
      Math.round(layout.faceLeft * DOTS_PER_MM) +
      Math.floor((faceWidth * DOTS_PER_MM - width) / 2),
    top:
      Math.round(layout.faceTop * DOTS_PER_MM) +
      Math.floor((faceHeight * DOTS_PER_MM - height) / 2),
  };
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
  const barcode = barcodeBounds(layout);
  return (
    faceLeft + faceWidth <= width &&
    faceTop + faceHeight <= height &&
    barcode.left + barcode.width <= PRINTHEAD_WIDTH_MM * DOTS_PER_MM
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
  const [{ default: JsBarcode }, { BitMatrix }] = await Promise.all([
    import("jsbarcode"),
    import("@zxing/library"),
  ]);
  const generated: { encodings?: { data: string }[] } = {};
  JsBarcode(generated, barcode, { format: "CODE93" });
  const bars = generated.encodings?.[0]?.data;
  if (bars?.length !== BARCODE_INK_DOTS) {
    throw new Error("The barcode does not fit the printable face.");
  }
  const width = Math.round(
    Math.min(layout.width, PRINTHEAD_WIDTH_MM) * DOTS_PER_MM,
  );
  const height = Math.round(layout.height * DOTS_PER_MM);
  const { left, top } = barcodeBounds(layout);
  const raster = new BitMatrix(width, height);
  for (let index = 0; index < bars.length; index++) {
    if (bars[index] !== "1") continue;
    const position = QUIET_ZONE_DOTS + index;
    if (layout.faceOrientation === "landscape") {
      raster.setRegion(left + position, top, 1, BAR_HEIGHT_DOTS);
    } else {
      raster.setRegion(left, top + position, BAR_HEIGHT_DOTS, 1);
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
