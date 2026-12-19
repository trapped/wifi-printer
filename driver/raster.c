// Keep the platform's versioned libcups header layout out of Rust.
#include <cups/raster.h>
#include <stdint.h>

int next_page(cups_raster_t *stream, uint32_t *fields) {
    cups_page_header2_t h;
    if (!cupsRasterReadHeader2(stream, &h))
        return 0;
    if (h.HWResolution[0] != h.HWResolution[1] ||
        h.cupsBitsPerPixel != 8 || h.cupsBitsPerColor != 8 ||
        h.cupsBytesPerLine != h.cupsWidth ||
        (h.cupsColorSpace != CUPS_CSPACE_K && h.cupsColorSpace != CUPS_CSPACE_W &&
         h.cupsColorSpace != CUPS_CSPACE_SW) || h.Duplex)
        return -1;
    fields[0] = h.PageSize[0];
    fields[1] = h.PageSize[1];
    fields[2] = h.HWResolution[0];
    fields[3] = h.cupsWidth;
    fields[4] = h.cupsHeight;
    fields[5] = h.cupsColorSpace == CUPS_CSPACE_K;
    fields[6] = h.NumCopies;
    fields[7] = h.MediaPosition;
    fields[8] = h.cupsMediaType;
    return 1;
}
