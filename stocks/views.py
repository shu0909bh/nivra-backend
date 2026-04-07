from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from .services import get_quote, get_history, get_info, search_symbols, get_movers


class QuoteView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, symbol):
        data = get_quote(symbol.upper())
        if 'error' in data:
            return Response(data, status=404)
        return Response(data)


class HistoryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, symbol):
        period = request.query_params.get('period', '1y')
        data = get_history(symbol.upper(), period)
        return Response(data)


class InfoView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, symbol):
        data = get_info(symbol.upper())
        if 'error' in data:
            return Response(data, status=404)
        return Response(data)


class SearchView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        query = request.query_params.get('q', '').strip().upper()
        if not query:
            return Response({'results': []})
        return Response({'results': search_symbols(query)})


class MoversView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(get_movers())
