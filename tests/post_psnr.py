#!/usr/bin/env python3
"""Image-quality metrics for denoiser evaluation (owner: post).

    python3 tests/post_psnr.py REF.beauty.npy TEST1.npy [TEST2.npy ...] [--mask REF.depth.npy] [--json]

All inputs are linear HDR float32 HxWx3 .npy files (Setpiece AOVs). Metrics are computed after a fixed display transform
(x/(1+x), gamma 2.2) because that is what a viewer sees, plus relMSE on the linear data:
  psnr      dB over the whole frame, display space            (higher is better)
  psnr_obj  dB over pixels where the mask (depth > 0) is set   (subject only, ignores empty background)
  ssim      mean structural similarity of display luma, 11x11 gaussian window (1 = identical)
  relmse    mean((a-b)^2 / (ref^2 + 1e-2)) on linear radiance (lower is better; HDR-aware)
Exit code 0 always; use --min-psnr X to turn it into a regression check (exit 1 if any test image is below X dB).
"""
import argparse, json, sys
import numpy as np

def display(x):
    x = np.clip(np.nan_to_num(x.astype(np.float64)), 0, None)
    return (x / (1.0 + x)) ** (1 / 2.2)

def gauss_blur(a, sigma=1.5, radius=5):
    k = np.exp(-0.5 * (np.arange(-radius, radius + 1) / sigma) ** 2); k /= k.sum()
    a = np.pad(a, radius, mode="reflect")
    a = sum(k[i] * a[i:i + a.shape[0] - 2 * radius, :] for i in range(2 * radius + 1))
    a = sum(k[i] * a[:, i:i + a.shape[1] - 2 * radius] for i in range(2 * radius + 1))
    return a

def ssim(a, b):
    c1, c2 = 0.01 ** 2, 0.03 ** 2
    mu_a, mu_b = gauss_blur(a), gauss_blur(b)
    va = gauss_blur(a * a) - mu_a ** 2; vb = gauss_blur(b * b) - mu_b ** 2; cov = gauss_blur(a * b) - mu_a * mu_b
    s = ((2 * mu_a * mu_b + c1) * (2 * cov + c2)) / ((mu_a ** 2 + mu_b ** 2 + c1) * (va + vb + c2))
    return float(s.mean())

def psnr(a, b, mask=None):
    d = (a - b) ** 2
    if mask is not None:
        if mask.sum() == 0: return float("nan")
        d = d[mask]
    m = d.mean()
    return float(99.0 if m <= 1e-12 else 10 * np.log10(1.0 / m))

def metrics(ref, test, mask=None):
    dr, dt = display(ref), display(test)
    w = np.array([0.2126, 0.7152, 0.0722])
    rel = ((test.astype(np.float64) - ref) ** 2 / (ref.astype(np.float64) ** 2 + 1e-2)).mean()
    return {"psnr": round(psnr(dr, dt), 2), "psnr_obj": round(psnr(dr, dt, mask), 2) if mask is not None else None,
            "ssim": round(ssim(dr @ w, dt @ w), 4), "relmse": round(float(rel), 5)}

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ref"); ap.add_argument("tests", nargs="+"); ap.add_argument("--mask"); ap.add_argument("--json", action="store_true")
    ap.add_argument("--min-psnr", type=float, default=None)
    a = ap.parse_args()
    ref = np.load(a.ref); mask = None
    if a.mask:
        mask = np.load(a.mask) > 0
    out, ok = {}, True
    for t in a.tests:
        img = np.load(t)
        if img.shape != ref.shape:
            print(f"{t}: shape {img.shape} != {ref.shape}", file=sys.stderr); ok = False; continue
        out[t] = metrics(ref, img, mask)
        if a.min_psnr is not None and out[t]["psnr"] < a.min_psnr: ok = False
    if a.json:
        print(json.dumps(out, indent=1))
    else:
        print(f"{'image':58s} {'psnr':>7s} {'psnr_obj':>8s} {'ssim':>7s} {'relmse':>8s}")
        for k, m in out.items():
            print(f"{k[-58:]:58s} {m['psnr']:7.2f} {m['psnr_obj'] if m['psnr_obj'] is not None else float('nan'):8.2f} {m['ssim']:7.4f} {m['relmse']:8.5f}")
    return 0 if ok else 1

if __name__ == "__main__":
    sys.exit(main())
