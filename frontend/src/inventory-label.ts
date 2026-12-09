import Decimal from "decimal.js";
import { isGeneratedInventoryBarcode } from "./barcode-camera";

const DOTS_PER_MM = 8;
const PRINTHEAD_WIDTH_MM = 80;
const MAX_SHORT_LABEL_ID = 99_999;
const QUIET_ZONE_MODULES = 10;
const SHORT_NARROW_DOTS = 2;
const SHORT_WIDE_DOTS = 5;
// Each ITF digit pair has four wide and six narrow runs. Its guards add
// one wide and six narrow runs. Code 93 is the fallback for higher IDs.
const SHORT_INK_DOTS = 13 * SHORT_WIDE_DOTS + 24 * SHORT_NARROW_DOTS;
const LONG_INK_DOTS = (10 + 4) * 9 + 1;
const BAR_HEIGHT_DOTS = 6 * DOTS_PER_MM;

function shortLabel(id: number): string {
  const digits = String(id).padStart(5, "0");
  const sum = Array.from(digits).reduce(
    (total, digit, index) => total + Number(digit) * (index % 2 === 0 ? 3 : 1),
    0,
  );
  return digits + ((10 - (sum % 10)) % 10);
}

export function inventoryLabelId(code: string): number | undefined {
  if (!/^[0-9]{6}$/.test(code)) return;
  const id = Number(code.slice(0, 5));
  if (id > 0 && shortLabel(id) === code) return id;
}

export function inventoryLabelCode({
  id,
  barcode,
}: {
  id: number;
  barcode?: unknown;
}) {
  if (typeof barcode !== "string" || !isGeneratedInventoryBarcode(barcode))
    return;
  return Number.isInteger(id) && id > 0 && id <= MAX_SHORT_LABEL_ID
    ? shortLabel(id)
    : barcode;
}

type FaceOrientation = "landscape" | "portrait";

type DetailsFace = {
  left: number;
  top: number;
  orientation: FaceOrientation;
};

export type InventoryLabelDetails = {
  id: number;
  weight: string;
  karat: number;
  making_per_gram: string | null;
};

export type InventoryLabelJob = {
  barcode: string;
  details?: InventoryLabelDetails;
};

export type InventoryLabelLayout = {
  width: number;
  height: number;
  faceLeft: number;
  faceTop: number;
  faceOrientation: FaceOrientation;
  detailsFace?: DetailsFace;
};

function faceSize(orientation: FaceOrientation) {
  return orientation === "landscape" ? [20, 10] : [10, 20];
}

function barcodeBounds(
  layout: InventoryLabelLayout,
  symbolWidth = SHORT_INK_DOTS + 2 * QUIET_ZONE_MODULES * SHORT_NARROW_DOTS,
) {
  const [faceWidth, faceHeight] = faceSize(layout.faceOrientation);
  const landscape = layout.faceOrientation === "landscape";
  const width = landscape ? symbolWidth : BAR_HEIGHT_DOTS;
  const height = landscape ? BAR_HEIGHT_DOTS : symbolWidth;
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
  if (
    faceLeft + faceWidth > width ||
    faceTop + faceHeight > height ||
    barcode.left + barcode.width > PRINTHEAD_WIDTH_MM * DOTS_PER_MM
  ) {
    return false;
  }

  const face = layout.detailsFace;
  if (!face) return true;
  if (
    ![face.left, face.top].every(Number.isFinite) ||
    face.left < 0 ||
    face.top < 0 ||
    (face.orientation !== "landscape" && face.orientation !== "portrait")
  ) {
    return false;
  }
  const [detailsWidth, detailsHeight] = faceSize(face.orientation);
  return (
    face.left + detailsWidth <= Math.min(width, PRINTHEAD_WIDTH_MM) &&
    face.top + detailsHeight <= height &&
    (face.left + detailsWidth <= faceLeft ||
      face.left >= faceLeft + faceWidth ||
      face.top + detailsHeight <= faceTop ||
      face.top >= faceTop + faceHeight)
  );
}

export async function rasterizeInventoryLabel(
  barcode: string,
  layout: InventoryLabelLayout,
) {
  const short = inventoryLabelId(barcode) !== undefined;
  if (!short && !isGeneratedInventoryBarcode(barcode)) {
    throw new Error("Only generated inventory barcodes can be printed.");
  }
  if (!validateInventoryLabelLayout(layout)) {
    throw new Error("The label must fit inside the full tag.");
  }
  const [{ default: JsBarcode }, { BitMatrix }] = await Promise.all([
    import("jsbarcode"),
    import("@zxing/library"),
  ]);
  const generated: { encodings?: { data: string }[] } = {};
  JsBarcode(generated, barcode, { format: short ? "ITF" : "CODE93" });
  let bars = generated.encodings?.[0]?.data;
  if (short && bars) {
    // Map the encoder's narrow and wide runs to two and five printer dots.
    bars = bars.replace(/1+|0+/g, (run) =>
      run[0].repeat(run.length === 1 ? SHORT_NARROW_DOTS : SHORT_WIDE_DOTS),
    );
  }
  if (bars?.length !== (short ? SHORT_INK_DOTS : LONG_INK_DOTS)) {
    throw new Error("The barcode does not fit the printable face.");
  }
  const width = Math.round(
    Math.min(layout.width, PRINTHEAD_WIDTH_MM) * DOTS_PER_MM,
  );
  const height = Math.round(layout.height * DOTS_PER_MM);
  const margin = QUIET_ZONE_MODULES * (short ? SHORT_NARROW_DOTS : 1);
  const { left, top } = barcodeBounds(layout, bars.length + 2 * margin);
  const raster = new BitMatrix(width, height);
  for (let index = 0; index < bars.length; index++) {
    if (bars[index] !== "1") continue;
    const position = margin + index;
    if (layout.faceOrientation === "landscape") {
      raster.setRegion(left + position, top, 1, BAR_HEIGHT_DOTS);
    } else {
      raster.setRegion(left, top + position, BAR_HEIGHT_DOTS, 1);
    }
  }
  return raster;
}

function drawPieceDetails(
  context: CanvasRenderingContext2D,
  face: DetailsFace,
  details: InventoryLabelDetails,
) {
  if (details.making_per_gram == null) {
    throw new Error("Piece details are unavailable for printing.");
  }
  const weight = new Decimal(details.weight);
  const rate = new Decimal(details.making_per_gram);
  const lines = [
    `${weight.toFixed()} g`,
    `${details.karat}K`,
    `${rate.toFixed(Math.max(2, rate.decimalPlaces()))} USD/g`,
  ];
  const [width, height] = faceSize(face.orientation);
  context.save();
  context.translate(
    Math.round((face.left + width / 2) * DOTS_PER_MM),
    Math.round((face.top + height / 2) * DOTS_PER_MM),
  );
  if (face.orientation === "portrait") context.rotate(Math.PI / 2);
  context.fillStyle = "#000";
  context.font = "bold 18px sans-serif";
  context.textAlign = "center";
  context.textBaseline = "middle";
  lines.forEach((line, index) =>
    context.fillText(line, 0, (index - 1) * 23, 152),
  );
  context.restore();
}

export async function renderInventoryLabel(
  barcode: string,
  layout: InventoryLabelLayout,
  details?: InventoryLabelDetails,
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
  if (layout.detailsFace) {
    if (!details)
      throw new Error("Piece details are unavailable for printing.");
    drawPieceDetails(context, layout.detailsFace, details);
  }
  return canvas;
}
