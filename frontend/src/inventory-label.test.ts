import {
  BarcodeFormat,
  BitArray,
  Code93Reader,
  ITFReader,
} from "@zxing/library";
import { describe, expect, it, vi } from "vitest";
import {
  rasterizeInventoryLabel,
  renderInventoryLabel,
  validateInventoryLabelLayout,
  inventoryLabelCode,
  inventoryLabelId,
  type InventoryLabelLayout,
} from "./inventory-label";

const barcode = "GI0123ABXZ";
const shortCode = "000017";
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

  it("keeps the second face on the stock and away from the barcode face", () => {
    const layout = { ...landscape, width: 48, height: 30 };
    const second = { left: 3.5, top: 15, orientation: "landscape" } as const;
    expect(
      validateInventoryLabelLayout({ ...layout, detailsFace: second }),
    ).toBe(true);
    expect(
      validateInventoryLabelLayout({
        ...layout,
        detailsFace: { ...second, top: 13.875 },
      }),
    ).toBe(false);
    expect(
      validateInventoryLabelLayout({
        ...layout,
        detailsFace: { ...second, left: 28.125 },
      }),
    ).toBe(false);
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
  it("assigns six digits to supported IDs and retains the full code for higher IDs", () => {
    expect(inventoryLabelCode({ id: 1, barcode })).toBe(shortCode);
    expect(inventoryLabelCode({ id: 99_999, barcode })).toBe("999991");
    expect(inventoryLabelCode({ id: 100_000, barcode })).toBe(barcode);
    expect(inventoryLabelId(shortCode)).toBe(1);
    expect(inventoryLabelId("000018")).toBeUndefined();
    expect(inventoryLabelId("000000")).toBeUndefined();
  });

  it.each([landscape, portrait])(
    "prints and decodes two-dot ITF labels on the $faceOrientation face",
    async (layout) => {
      const raster = await rasterizeInventoryLabel(shortCode, layout);
      const [left, top, width, height] = raster.getEnclosingRectangle()!;
      const horizontal = layout.faceOrientation === "landscape";
      const scan = new BitArray(
        horizontal ? raster.getWidth() : raster.getHeight(),
      );
      for (let position = 0; position < scan.getSize(); position++) {
        const dark = horizontal
          ? raster.get(position, top + height / 2)
          : raster.get(left + width / 2, position);
        if (dark) scan.set(position);
      }
      const start = horizontal ? left : top;
      const inkWidth = horizontal ? width : height;
      const end = start + inkWidth;
      expect(inkWidth).toBe(113);
      expect(scan.isRange(start, start + 2, true)).toBe(true);
      expect(scan.get(start + 2)).toBe(false);
      expect(scan.isRange(start - 20, start, false)).toBe(true);
      expect(scan.isRange(end, end + 20, false)).toBe(true);
      const decoded = new ITFReader().decodeRow(0, scan);
      expect(decoded.getBarcodeFormat()).toBe(BarcodeFormat.ITF);
      expect(decoded.getText()).toBe(shortCode);
    },
  );

  it("keeps the symbol and quiet zone inside the 80 mm printhead", async () => {
    const wide = { ...landscape, width: 82, faceLeft: 60 };
    expect(validateInventoryLabelLayout(wide)).toBe(true);
    const raster = await rasterizeInventoryLabel(barcode, wide);
    expect(raster.getWidth()).toBe(640);
    expect(validateInventoryLabelLayout({ ...wide, faceLeft: 62 })).toBe(false);
  });

  it.each([
    { layout: landscape, size: [208, 160], ink: [44, 48, 127, 48] },
    { layout: portrait, size: [224, 312], ink: [68, 122, 48, 127] },
  ])(
    "centers a decodable linear barcode on the $layout.faceOrientation face",
    async ({ layout, size, ink }) => {
      const raster = await rasterizeInventoryLabel(barcode, layout);
      const width = raster.getWidth();
      const height = raster.getHeight();
      expect([width, height]).toEqual(size);
      expect(Array.from(raster.getEnclosingRectangle() ?? [])).toEqual(ink);
      const horizontal = layout.faceOrientation === "landscape";
      const [left, top, inkWidth, inkHeight] = ink;
      const scan = new BitArray(horizontal ? width : height);
      for (let position = 0; position < scan.getSize(); position++) {
        const dark = horizontal
          ? raster.get(position, top + inkHeight / 2)
          : raster.get(left + inkWidth / 2, position);
        if (dark) scan.set(position);
      }
      const start = horizontal ? left : top;
      const end = start + (horizontal ? inkWidth : inkHeight);
      expect(scan.isRange(start - 10, start, false)).toBe(true);
      expect(scan.isRange(end, end + 10, false)).toBe(true);
      const decoded = new Code93Reader().decodeRow(0, scan);
      expect(decoded.getBarcodeFormat()).toBe(BarcodeFormat.CODE_93);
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

  it("draws weight, karat, and USD per gram on the second face", async () => {
    const context = {
      fillRect: vi.fn(),
      save: vi.fn(),
      restore: vi.fn(),
      translate: vi.fn(),
      fillText: vi.fn(),
    };
    const getContext = vi
      .spyOn(HTMLCanvasElement.prototype, "getContext")
      .mockReturnValue(context as unknown as CanvasRenderingContext2D);
    try {
      const layout: InventoryLabelLayout = {
        ...landscape,
        width: 48,
        height: 30,
        detailsFace: { left: 1, top: 17.5, orientation: "landscape" },
      };
      await renderInventoryLabel(shortCode, layout, {
        id: 1,
        weight: "5.230",
        karat: 21,
        making_per_gram: "6.5000",
      });
      expect(context.translate).toHaveBeenCalledWith(88, 180);
      expect(context.fillText.mock.calls).toEqual([
        ["5.23 g", 0, -23, 152],
        ["21K", 0, 0, 152],
        ["6.50 USD/g", 0, 23, 152],
      ]);
    } finally {
      getContext.mockRestore();
    }
  });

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
      expect(fills[1]).toEqual(["#000", 44, 48, 1, 1]);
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
