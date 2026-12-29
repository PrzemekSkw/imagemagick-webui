"""
Single source of truth for "may this caller touch this record?".

Every route that loads an image or a job by its identifier goes through these
helpers. A record the caller may not access is reported as 404, exactly like a
record that does not exist, so identifiers cannot be probed.

Rules:
- signed-in user: their own records, plus ownerless ones in open mode
- anonymous visitor (only possible with REQUIRE_LOGIN=false): ownerless records
"""

from typing import List, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import false, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.image import Image
from app.models.job import Job
from app.models.project import Project
from app.models.user import User


def accessible_by(model, user: Optional[User]):
    """SQL condition matching the rows of `model` that `user` may access."""
    if settings.require_login:
        # Fail closed: without a user nothing matches, even if a route forgot
        # to enforce the login itself.
        return model.user_id == user.id if user else false()
    if user is None:
        return model.user_id.is_(None)
    return or_(model.user_id == user.id, model.user_id.is_(None))


async def get_accessible_image(
    db: AsyncSession, image_id: int, user: Optional[User]
) -> Image:
    """Load one image, or raise 404 if it is missing or belongs to someone else."""
    result = await db.execute(
        select(Image).where(Image.id == image_id, accessible_by(Image, user))
    )
    image = result.scalar_one_or_none()
    if image is None:
        raise HTTPException(status_code=404, detail="Image not found")
    return image


async def get_accessible_images(
    db: AsyncSession, image_ids: Sequence[int], user: Optional[User]
) -> List[Image]:
    """Load the accessible images among `image_ids`; raise 404 if there are none."""
    result = await db.execute(
        select(Image).where(Image.id.in_(image_ids), accessible_by(Image, user))
    )
    images = list(result.scalars().all())
    if not images:
        raise HTTPException(status_code=404, detail="No images found")
    return images


async def get_accessible_job(
    db: AsyncSession, job_id: str, user: Optional[User]
) -> Job:
    """Load one job, or raise 404 if it is missing or belongs to someone else."""
    result = await db.execute(
        select(Job).where(Job.job_id == job_id, accessible_by(Job, user))
    )
    job = result.scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


async def get_own_project(
    db: AsyncSession, project_id: int, user: Optional[User]
) -> Project:
    """Load a project of `user`. Projects always need an account."""
    if user is not None:
        result = await db.execute(
            select(Project).where(
                Project.id == project_id, Project.user_id == user.id
            )
        )
        project = result.scalar_one_or_none()
        if project is not None:
            return project
    raise HTTPException(status_code=404, detail="Project not found")
