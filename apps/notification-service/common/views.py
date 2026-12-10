from typing import Any

from rest_framework.exceptions import AuthenticationFailed
from rest_framework.request import Request
from rest_framework.views import APIView


# APIView for passenger routes that also refuses a deleted account (NFR-056, A-09). Core revokes a deleted account's
# sessions at once, but this service verifies tokens locally, so an unexpired token would still pass IsPassenger. After
# the usual checks, a passenger core reported deleted gets 401. No docstring on purpose: drf-spectacular would copy it
# into the description of every passenger route that has none of its own.
class PassengerAPIView(APIView):
    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        from notifications.models import DeletedPassenger  # local: common must not import apps at module load

        if DeletedPassenger.objects.filter(passenger_id=request.user.id).exists():
            raise AuthenticationFailed()
