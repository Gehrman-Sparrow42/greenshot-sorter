// HDR screenshot tone mapping for ShareX, replacing HDRScreenCapture.ApplyColorCorrection.
//
// Derived from ShareX (https://github.com/ShareX/ShareX), Copyright (c) 2007-2026 ShareX Team.
// Licensed under the GNU General Public License, version 2 or later, like the original.
//
// ShareX 22.5 keeps pixels up to SDR white as they are and takes brighter pixels from the
// Windows tone mapper, which places SDR white far lower (about 164 of 255). Bright areas
// therefore come out darker than their surroundings, with inverted edges. This version sends
// every pixel of a frame through one continuous curve.

using System;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using ShareX.HelpersLib;
using SkiaSharp;
using Vortice.Direct3D;
using Vortice.Direct3D11;
using Vortice.DXGI;

namespace ShareX.HdrToneMap
{
    public static class HdrCapture
    {
        private const uint FrameAcquireTimeout = 500;
        private const int MaxFrameAcquireAttempts = 3;
        private const float SceneReferredSdrWhiteNits = 80f;

        // Relative to SDR white (1.0). Values below the knee keep their exact brightness.
        public const float Knee = 0.5f;

        // Share of the brightest pixels allowed to clip, so a few stray pixels do not dim the image.
        private const double ClippedShare = 0.001;

        private const int PeakBinsPerUnit = 32;
        private const int PeakBins = 128 * PeakBinsPerUnit;
        private const int EncodeSteps = 16384;

        private static readonly byte[] srgbTable = CreateSrgbTable();

        private static readonly Format[] supportedFormats =
        {
            Format.R16G16B16A16_Float,
            Format.R10G10B10A2_UNorm,
            Format.B8G8R8A8_UNorm
        };

        public static bool Apply(SKBitmap destination, Rectangle captureRectangle)
        {
            if (destination.ColorType != SKColorType.Bgra8888)
            {
                return false;
            }

            using IDXGIFactory1 factory = Vortice.DXGI.DXGI.CreateDXGIFactory1<IDXGIFactory1>();
            bool corrected = false;

            for (uint adapterIndex = 0; factory.EnumAdapters1(adapterIndex, out IDXGIAdapter1 adapter).Success; adapterIndex++)
            {
                using (adapter)
                {
                    for (uint outputIndex = 0; adapter.EnumOutputs(outputIndex, out IDXGIOutput output).Success; outputIndex++)
                    {
                        using (output)
                        {
                            try
                            {
                                corrected |= ApplyOutput(adapter, output, destination, captureRectangle);
                            }
                            catch (Exception e)
                            {
                                DebugHelper.WriteException(e, "HDR capture failed for a display output.");
                            }
                        }
                    }
                }
            }

            return corrected;
        }

        private static unsafe bool ApplyOutput(IDXGIAdapter1 adapter, IDXGIOutput output, SKBitmap destination,
            Rectangle captureRectangle)
        {
            using IDXGIOutput6 output6 = output.QueryInterface<IDXGIOutput6>();
            OutputDescription1 description = output6.Description1;
            Rectangle bounds = Rectangle.FromLTRB(description.DesktopCoordinates.Left, description.DesktopCoordinates.Top,
                description.DesktopCoordinates.Right, description.DesktopCoordinates.Bottom);
            Rectangle area = Rectangle.Intersect(captureRectangle, bounds);

            if (!description.AttachedToDesktop || description.ColorSpace != ColorSpaceType.RgbFullG2084NoneP2020 || area.IsEmpty)
            {
                return false;
            }

            D3D11.D3D11CreateDevice(adapter, DriverType.Unknown, DeviceCreationFlags.BgraSupport,
                [FeatureLevel.Level_11_1, FeatureLevel.Level_11_0], out ID3D11Device device,
                out ID3D11DeviceContext context).CheckError();

            using (device)
            using (context)
            {
                using IDXGIOutput5 output5 = output.QueryInterface<IDXGIOutput5>();
                using IDXGIOutputDuplication duplication = output5.DuplicateOutput1(device, supportedFormats);
                using ID3D11Texture2D frame = CopyDesktopFrame(duplication, device, context);

                if (frame == null)
                {
                    return false;
                }

                Texture2DDescription texture = frame.Description;
                bool rotated = description.Rotation is ModeRotation.Rotate90 or ModeRotation.Rotate270;

                if ((rotated ? texture.Height : texture.Width) != bounds.Width ||
                    (rotated ? texture.Width : texture.Height) != bounds.Height)
                {
                    return false;
                }

                context.Map(frame, 0, MapMode.Read, Vortice.Direct3D11.MapFlags.None, out MappedSubresource mapped).CheckError();

                try
                {
                    area.Offset(-bounds.X, -bounds.Y);
                    ToneMap(mapped.DataPointer, (int)mapped.RowPitch, texture.Format == Format.R10G10B10A2_UNorm,
                        (int)texture.Width, (int)texture.Height, description.Rotation,
                        DisplayConfigHelper.GetSdrWhiteScale(description.DeviceName), area, destination,
                        area.X + bounds.X - captureRectangle.X, area.Y + bounds.Y - captureRectangle.Y);
                    return true;
                }
                finally
                {
                    context.Unmap(frame, 0);
                }
            }
        }

        private static ID3D11Texture2D CopyDesktopFrame(IDXGIOutputDuplication duplication, ID3D11Device device,
            ID3D11DeviceContext context)
        {
            for (int attempt = 0; attempt < MaxFrameAcquireAttempts; attempt++)
            {
                DwmFlush();

                if (duplication.AcquireNextFrame(FrameAcquireTimeout, out OutduplFrameInfo info, out IDXGIResource resource).Failure)
                {
                    return null;
                }

                try
                {
                    using (resource)
                    {
                        // A new duplication can first report a pointer-only update that has no desktop image yet.
                        if (info.LastPresentTime == 0)
                        {
                            continue;
                        }

                        using ID3D11Texture2D desktop = resource.QueryInterface<ID3D11Texture2D>();
                        Texture2DDescription description = desktop.Description;

                        if (description.Format != Format.R16G16B16A16_Float && description.Format != Format.R10G10B10A2_UNorm)
                        {
                            return null;
                        }

                        description.Usage = ResourceUsage.Staging;
                        description.BindFlags = BindFlags.None;
                        description.CPUAccessFlags = CpuAccessFlags.Read;
                        description.MiscFlags = ResourceOptionFlags.None;

                        ID3D11Texture2D staging = device.CreateTexture2D(description);
                        context.CopyResource(staging, desktop);
                        return staging;
                    }
                }
                finally
                {
                    duplication.ReleaseFrame();
                }
            }

            return null;
        }

        /// <summary>Writes the area of an HDR frame (scRGB half floats or HDR10) to an sRGB bitmap.</summary>
        public static unsafe void ToneMap(IntPtr source, int rowPitch, bool hdr10, int width, int height,
            ModeRotation rotation, float sdrWhiteScale, Rectangle area, SKBitmap destination, int left, int top)
        {
            int pixelSize = hdr10 ? 4 : 8;
            byte* origin = (byte*)source;
            nint stepX = pixelSize;
            nint stepY = rowPitch;

            // Walk the unrotated texture in the order of the rotated desktop.
            switch (rotation)
            {
                case ModeRotation.Rotate90:
                    origin += (nint)(height - 1) * rowPitch;
                    (stepX, stepY) = (-rowPitch, pixelSize);
                    break;
                case ModeRotation.Rotate180:
                    origin += (nint)(height - 1) * rowPitch + (nint)(width - 1) * pixelSize;
                    (stepX, stepY) = (-pixelSize, -rowPitch);
                    break;
                case ModeRotation.Rotate270:
                    origin += (nint)(width - 1) * pixelSize;
                    (stepX, stepY) = (rowPitch, -pixelSize);
                    break;
            }

            origin += area.X * stepX + area.Y * stepY;
            float[] linear = hdr10 ? CreatePqTable(sdrWhiteScale) : CreateHalfTable(sdrWhiteScale);
            float peak = FindPeak(origin, stepX, stepY, area.Size, hdr10, linear);

            byte* target = (byte*)destination.GetPixels() + (nint)top * destination.RowBytes + left * 4;
            nint targetPitch = destination.RowBytes;

            Parallel.For(0, area.Height, y =>
            {
                byte* pixel = origin + y * stepY;
                byte* output = target + y * targetPitch;

                for (int x = 0; x < area.Width; x++, pixel += stepX, output += 4)
                {
                    float maximum = Read(pixel, hdr10, linear, out float red, out float green, out float blue);
                    float scale = maximum > Knee ? Curve(maximum, peak) / maximum : 1f;
                    output[0] = srgbTable[(int)(blue * scale * EncodeSteps + 0.5f)];
                    output[1] = srgbTable[(int)(green * scale * EncodeSteps + 0.5f)];
                    output[2] = srgbTable[(int)(red * scale * EncodeSteps + 0.5f)];
                    output[3] = 255;
                }
            });

            destination.NotifyPixelsChanged();
        }

        /// <summary>Maps [0, peak] to [0, 1]: the identity up to the knee, then a smooth shoulder.</summary>
        /// <remarks>With a peak of 1 (nothing above SDR white) it is the identity everywhere.</remarks>
        public static float Curve(float value, float peak)
        {
            if (value <= Knee)
            {
                return value;
            }

            float position = Math.Min((value - Knee) / (peak - Knee), 1f);
            float strength = (peak - Knee) / (1f - Knee);
            return Knee + (1f - Knee) * strength * position / (1f + (strength - 1f) * position);
        }

        private static unsafe float FindPeak(byte* origin, nint stepX, nint stepY, Size size, bool hdr10, float[] linear)
        {
            long[] histogram = new long[PeakBins];

            Parallel.For(0, size.Height, () => new int[PeakBins], (y, _, counts) =>
            {
                byte* pixel = origin + y * stepY;

                for (int x = 0; x < size.Width; x++, pixel += stepX)
                {
                    float maximum = Read(pixel, hdr10, linear, out float _, out float _, out float _);
                    counts[Math.Min((int)(maximum * PeakBinsPerUnit), PeakBins - 1)]++;
                }

                return counts;
            }, counts =>
            {
                lock (histogram)
                {
                    for (int i = 0; i < PeakBins; i++)
                    {
                        histogram[i] += counts[i];
                    }
                }
            });

            long clipped = (long)((long)size.Width * size.Height * ClippedShare);
            int bin = PeakBins - 1;

            for (long above = histogram[bin]; above <= clipped && bin > PeakBinsPerUnit; above += histogram[bin])
            {
                bin--;
            }

            // SDR white itself falls in the first bin above 1.0.
            return bin <= PeakBinsPerUnit ? 1f : (bin + 1f) / PeakBinsPerUnit;
        }

        private static unsafe float Read(byte* pixel, bool hdr10, float[] linear, out float red, out float green, out float blue)
        {
            if (hdr10)
            {
                uint packed = *(uint*)pixel;
                float r = linear[packed & 0x3FF];
                float g = linear[(packed >> 10) & 0x3FF];
                float b = linear[(packed >> 20) & 0x3FF];

                // Rec. 2020 to sRGB primaries; colors outside sRGB are clipped at zero.
                red = Math.Max(1.660491f * r - 0.587641f * g - 0.072850f * b, 0f);
                green = Math.Max(-0.124550f * r + 1.132900f * g - 0.008349f * b, 0f);
                blue = Math.Max(-0.018151f * r - 0.100579f * g + 1.118730f * b, 0f);
            }
            else
            {
                ushort* channels = (ushort*)pixel;
                red = linear[channels[0]];
                green = linear[channels[1]];
                blue = linear[channels[2]];
            }

            return Math.Max(red, Math.Max(green, blue));
        }

        private static float[] CreateHalfTable(float sdrWhiteScale)
        {
            float[] table = new float[65536];

            for (int i = 0; i < table.Length; i++)
            {
                float value = (float)BitConverter.UInt16BitsToHalf((ushort)i) / sdrWhiteScale;
                table[i] = value > 0f ? Math.Min(value, 1000f) : 0f; // Negative and NaN become black.
            }

            return table;
        }

        private static float[] CreatePqTable(float sdrWhiteScale)
        {
            const float m1 = 2610f / 16384f, m2 = 2523f / 32f, c1 = 3424f / 4096f, c2 = 2413f / 128f, c3 = 2392f / 128f;
            float[] table = new float[1024];

            for (int i = 0; i < table.Length; i++)
            {
                float power = MathF.Pow(i / 1023f, 1f / m2);
                float nits = 10000f * MathF.Pow(Math.Max(power - c1, 0f) / (c2 - c3 * power), 1f / m1);
                table[i] = nits / (SceneReferredSdrWhiteNits * sdrWhiteScale);
            }

            return table;
        }

        private static byte[] CreateSrgbTable()
        {
            byte[] table = new byte[EncodeSteps + 2];

            for (int i = 0; i < table.Length; i++)
            {
                float value = Math.Min((float)i / EncodeSteps, 1f);
                float encoded = value <= 0.0031308f ? value * 12.92f : 1.055f * MathF.Pow(value, 1f / 2.4f) - 0.055f;
                table[i] = (byte)MathF.Round(encoded * 255f);
            }

            return table;
        }

        [DllImport("dwmapi.dll")]
        private static extern int DwmFlush();
    }
}
