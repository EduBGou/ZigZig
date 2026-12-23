"""Firebase Cloud Messaging adapter.

The adapter is intentionally isolated behind small functions so the queue
processor can be tested without making external network calls. Credentials are
loaded lazily from ``FCM_CREDENTIALS_FILE`` (or the standard Google
application credentials) only when a push is actually sent.
"""

import os
import threading

_initialized = False
_init_lock = threading.Lock()


class FCMError(Exception):
    """Raised when a push notification could not be sent."""


class UnregisteredError(FCMError):
    """Raised when FCM reports that a device registration is no longer valid."""


def _ensure_initialized():
    global _initialized
    if _initialized:
        return

    with _init_lock:
        if _initialized:
            return
        try:
            import firebase_admin
            from firebase_admin import credentials
        except ImportError as exc:  # pragma: no cover - depends on deployment
            raise FCMError(
                "firebase-admin is not installed; push delivery is unavailable."
            ) from exc

        if not getattr(firebase_admin, "_apps", None):
            credentials_file = os.getenv("FCM_CREDENTIALS_FILE")
            try:
                if credentials_file:
                    cred = credentials.Certificate(credentials_file)
                    firebase_admin.initialize_app(cred)
                else:
                    firebase_admin.initialize_app()
            except Exception as exc:  # pragma: no cover - deployment tuning
                raise FCMError(f"could not initialize FCM: {exc}") from exc
        _initialized = True


def send_push(device, notification):
    """Send an in-app notification to one registered device via FCM."""

    _ensure_initialized()
    try:
        from firebase_admin import messaging
    except ImportError as exc:  # pragma: no cover - depends on deployment
        raise FCMError(
            "firebase-admin is not installed; push delivery is unavailable."
        ) from exc

    data = {str(key): str(value) for key, value in (notification.data or {}).items()}
    data.setdefault("notification_id", str(notification.pk))
    data.setdefault("type", str(notification.type))
    message = messaging.Message(
        token=device.registration_id,
        notification=messaging.Notification(
            title=notification.title,
            body=notification.body,
        ),
        data=data,
    )
    try:
        return messaging.send(message)
    except messaging.UnregisteredError as exc:
        raise UnregisteredError(str(exc)) from exc
    except Exception as exc:
        raise FCMError(str(exc)) from exc
