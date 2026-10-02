"""
Content negotiation for endpoints that return a file (PDF, PNG, CSV/XLSX) as a
plain HttpResponse rather than rendered data.

DRF checks a request's Accept header against the view's renderers *before* the
view runs. Production renders JSON only, so a request saying
"Accept: application/pdf" would be refused with 406 - for a view that was
going to return a PDF anyway. These views skip that check, and their own
`format` parameter (csv|xlsx) isn't mistaken for DRF's renderer override.
Error replies are still rendered with the first renderer (JSON).
"""


class FileDownloadNegotiation:
    def select_parser(self, request, parsers):
        return parsers[0] if parsers else None

    def select_renderer(self, request, renderers, format_suffix=None):
        return renderers[0], renderers[0].media_type
