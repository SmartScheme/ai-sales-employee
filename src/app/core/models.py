"""Imports every ORM model so Alembic and the mapper registry see the full schema."""

from app.modules.campaign.infrastructure.models import CampaignModel, ContactModel  # noqa: F401
from app.modules.identity.infrastructure.models import UserModel, UserSessionModel  # noqa: F401
from app.modules.notification.infrastructure.models import OutboxEventModel  # noqa: F401
from app.modules.qualification.infrastructure.models import QualificationModel  # noqa: F401
from app.modules.tenant.infrastructure.models import TenantApiKeyModel, TenantModel  # noqa: F401
from app.modules.voice.infrastructure.models import CallSessionModel  # noqa: F401
