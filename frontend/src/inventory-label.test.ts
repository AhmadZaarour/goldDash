import {
  BinaryBitmap,
  DecodeHintType,
  HybridBinarizer,
  QRCodeReader,
  RGBLuminanceSource,
} from "@zxing/library";
import { describe, expect, it, vi } from "vitest";
import {
  rasterizeInventoryLabel,
  renderInventoryLabel,
  validateInventoryLabelLayout,
  type InventoryLabelLayout,
} from "./inventory-label";

const barcode = "GI0123ABXZ";
const landscape: InventoryLabelLayout = {
  width: 26,
  height: 20,
  faceLeft: 3.5,
  faceTop: 4,
  faceOrientation: "landscape",
};
const portrait: InventoryLabelLayout = {
  width: 28,
  height: 39,
  faceLeft: 6.5,
  faceTop: 13.25,
  faceOrientation: "portrait",
};

describe("inventory label layouts", () => {
  it("accepts fractional offsets and a face that reaches the stock edge", () => {
    expect(validateInventoryLabelLayout(landscape)).toBe(true);
    expect(validateInventoryLabelLayout(portrait)).toBe(true);
    expect(
      validateInventoryLabelLayout({ ...landscape, faceLeft: 6, faceTop: 10 }),
    ).toBe(true);
  });

  it.each([
    { width: 19.875 },
    { width: 82.125 },
    { height: 14.875 },
    { height: 300.125 },
    { faceLeft: -0.125 },
    { faceLeft: 6.125 },
    { faceTop: 10.125 },
    { faceTop: Number.NaN },
    { faceOrientation: "portrait" },
  ] satisfies Partial<InventoryLabelLayout>[])(
    "rejects invalid dimensions or face placement %o",
    (override) => {
      expect(validateInventoryLabelLayout({ ...landscape, ...override })).toBe(
        false,
      );
    },
  );
});

describe("inventory label raster", () => {
  it("keeps the QR inside the 80 mm printhead even with 82 mm stock", async () => {
    const wide = { ...portrait, width: 82, faceLeft: 71 };
    expect(validateInventoryLabelLayout(wide)).toBe(true);
    const raster = await rasterizeInventoryLabel(barcode, wide);
    expect(raster.getWidth()).toBe(640);
    expect(validateInventoryLabelLayout({ ...wide, faceLeft: 72 })).toBe(false);
  });

  it.each([
    { layout: landscape, size: [208, 160], ink: [87, 51, 42, 42] },
    { layout: portrait, size: [224, 312], ink: [71, 165, 42, 42] },
  ])(
    "centers a decodable two-dot QR on the $layout.faceOrientation face",
    async ({ layout, size, ink }) => {
      const raster = await rasterizeInventoryLabel(barcode, layout);
      const width = raster.getWidth();
      const height = raster.getHeight();
      expect([width, height]).toEqual(size);
      expect(Array.from(raster.getEnclosingRectangle() ?? [])).toEqual(ink);
      const [left, top] = ink;
      // The ink bounds leave four two-dot quiet modules inside the 58-dot QR.
      expect(raster.get(left, top)).toBe(true);
      expect(raster.get(left - 8, top - 8)).toBe(false);
      expect(raster.get(left + 49, top + 49)).toBe(false);
      const luminance = Uint8ClampedArray.from(
        { length: width * height },
        (_, index) =>
          raster.get(index % width, Math.floor(index / width)) ? 0 : 255,
      );
      const bitmap = new BinaryBitmap(
        new HybridBinarizer(new RGBLuminanceSource(luminance, width, height)),
      );
      const decoded = new QRCodeReader().decode(
        bitmap,
        new Map([[DecodeHintType.PURE_BARCODE, true]]),
      );
      expect(decoded.getText()).toBe(barcode);
    },
  );

  it.each(["SV0123ABXZ", "GI0123ABXO", "gi0123abxz", barcode + "\n"])(
    "rejects a barcode outside the exact generated inventory format %j",
    async (value) => {
      await expect(rasterizeInventoryLabel(value, landscape)).rejects.toThrow(
        "Only generated inventory barcodes can be printed.",
      );
    },
  );

  it("draws only black dots over an opaque white carrier", async () => {
    const fills: Array<[string, ...number[]]> = [];
    const context = {
      fillStyle: "",
      fillRect(...rect: number[]) {
        fills.push([this.fillStyle, ...rect]);
      },
    };
    const getContext = vi
      .spyOn(HTMLCanvasElement.prototype, "getContext")
      .mockReturnValue(context as unknown as CanvasRenderingContext2D);
    try {
      const canvas = await renderInventoryLabel(barcode, landscape);
      expect([canvas.width, canvas.height]).toEqual([208, 160]);
      expect(getContext).toHaveBeenCalledWith("2d", { alpha: false });
      expect(fills[0]).toEqual(["#fff", 0, 0, 208, 160]);
      expect(fills[1]).toEqual(["#000", 87, 51, 1, 1]);
      expect(
        fills
          .slice(1)
          .every(
            ([color, , , width, height]) =>
              color === "#000" && width === 1 && height === 1,
          ),
      ).toBe(true);
    } finally {
      getContext.mockRestore();
    }
  });
});
