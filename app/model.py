from typing import Annotated, Optional
from pydantic import BaseModel, Field


class Movie(BaseModel):
    movie_name: str
    year: int
    genres: str
    rating: Optional[float] = None


class MoviesQuery(BaseModel):
    start_year: Optional[int] = Field(None, description="Start year of the movie, inclusive")
    end_year: Optional[int] = Field(None, description="End year of the movie, inclusive")
    genre: Optional[str] = Field(None, description="Genre to filter by (case-insensitive partial match)")
    limit: Optional[int] = Field(20, ge=1, le=20, description="Maximum number of results per page (max 20)")
    offset: Optional[int] = Field(0, ge=0, description="Number of results to skip for pagination")
