import csv
import gzip
import io
from typing import List, Optional
from pathlib import Path
from fastapi import APIRouter, UploadFile, File, HTTPException
from fastapi.responses import StreamingResponse
from fastapi import Query as FastAPIQuery
import asyncio
from app.model import MoviesQuery, Movie

router = APIRouter()

# In-memory storage for movies
movies_data: List[Movie] = []
movies_file_path = Path("movies.csv")


def load_movies_from_csv(file_path: Path) -> List[Movie]:
    """Load movies from CSV file."""
    movies = []
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                try:
                    year = int(row['year']) if row['year'] else None
                    rating = float(row['rating']) if row['rating'] else None
                    movies.append(Movie(
                        movie_name=row['movie_name'],
                        year=year,
                        genres=row['genres'],
                        rating=rating
                    ))
                except (ValueError, KeyError) as e:
                    # Skip invalid rows
                    continue
    except FileNotFoundError:
        pass
    return movies


def filter_movies(
    movies: List[Movie],
    start_year: Optional[int] = None,
    end_year: Optional[int] = None,
    genre: Optional[str] = None
) -> List[Movie]:
    """Filter movies based on criteria."""
    filtered = movies
    
    if start_year is not None:
        filtered = [m for m in filtered if m.year is not None and m.year >= start_year]
    
    if end_year is not None:
        filtered = [m for m in filtered if m.year is not None and m.year <= end_year]
    
    if genre:
        genre_lower = genre.lower()
        filtered = [m for m in filtered if genre_lower in m.genres.lower()]
    
    return filtered


# Initialize movies data (will be loaded on startup via main.py)


@router.post("/upload")
async def upload_movies(file: UploadFile = File(...)):
    """
    Upload a CSV file to replace the movie database.
    Expected CSV format: movie_name,year,genres,rating
    """
    if not file.filename.endswith('.csv'):
        raise HTTPException(status_code=400, detail="File must be a CSV file")
    
    try:
        # Read and parse the uploaded file
        contents = await file.read()
        text = contents.decode('utf-8')
        
        # Parse CSV
        reader = csv.DictReader(io.StringIO(text))
        new_movies = []
        
        for row in reader:
            try:
                year = int(row['year']) if row.get('year') else None
                rating = float(row['rating']) if row.get('rating') else None
                new_movies.append(Movie(
                    movie_name=row['movie_name'],
                    year=year,
                    genres=row.get('genres', ''),
                    rating=rating
                ))
            except (ValueError, KeyError):
                continue
        
        global movies_data
        movies_data = new_movies
        
        # Save to file
        movies_file_path.parent.mkdir(parents=True, exist_ok=True)
        with open(movies_file_path, 'w', encoding='utf-8', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=['movie_name', 'year', 'genres', 'rating'])
            writer.writeheader()
            for movie in movies_data:
                writer.writerow({
                    'movie_name': movie.movie_name,
                    'year': movie.year,
                    'genres': movie.genres,
                    'rating': movie.rating
                })
        
        return {
            "message": f"Successfully uploaded {len(movies_data)} movies",
            "count": len(movies_data)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error processing file: {str(e)}")


@router.get("/download")
async def download_movies():
    """
    Download the entire movie database as a gzipped CSV file.
    """
    if not movies_data:
        raise HTTPException(status_code=404, detail="No movies data available")
    
    # Create CSV in memory
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=['movie_name', 'year', 'genres', 'rating'])
    writer.writeheader()
    
    for movie in movies_data:
        writer.writerow({
            'movie_name': movie.movie_name,
            'year': movie.year,
            'genres': movie.genres,
            'rating': movie.rating
        })
    
    # Compress with gzip
    csv_bytes = output.getvalue().encode('utf-8')
    gzip_buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=gzip_buffer, mode='wb') as gz:
        gz.write(csv_bytes)
    
    gzip_buffer.seek(0)
    
    return StreamingResponse(
        io.BytesIO(gzip_buffer.read()),
        media_type="application/gzip",
        headers={
            "Content-Disposition": "attachment; filename=movies.csv.gz",
            "Content-Type": "application/gzip"
        }
    )


@router.post("/search")
async def search_movies(query: MoviesQuery):
    """
    Search movies by date range and/or genre.
    Returns a paginated list of matching movies (max 20 per page).
    """
    if not movies_data:
        raise HTTPException(status_code=404, detail="No movies data available")
    
    # Validate pagination parameters
    limit = min(query.limit or 20, 20)  # Enforce max 20
    offset = max(query.offset or 0, 0)  # Ensure non-negative
    
    filtered = filter_movies(
        movies_data,
        start_year=query.start_year,
        end_year=query.end_year,
        genre=query.genre
    )
    
    total_count = len(filtered)
    
    # Apply pagination
    paginated_movies = filtered[offset:offset + limit]
    
    return {
        "count": total_count,
        "limit": limit,
        "offset": offset,
        "has_more": offset + limit < total_count,
        "movies": [movie.dict() for movie in paginated_movies]
    }


@router.get("/search/stream")
async def search_movies_stream(
    start_year: Optional[int] = FastAPIQuery(None),
    end_year: Optional[int] = FastAPIQuery(None),
    genre: Optional[str] = FastAPIQuery(None),
    limit: Optional[int] = FastAPIQuery(20, ge=1, le=20),
    offset: Optional[int] = FastAPIQuery(0, ge=0)
):
    """
    Search movies with real-time progress updates via Server-Sent Events.
    Use this endpoint for long-running queries (>2 seconds).
    Supports pagination (max 20 per page).
    """
    if not movies_data:
        raise HTTPException(status_code=404, detail="No movies data available")
    
    # Validate pagination parameters
    limit = min(limit or 20, 20)  # Enforce max 20
    offset = max(offset or 0, 0)  # Ensure non-negative
    
    query = MoviesQuery(
        start_year=start_year,
        end_year=end_year,
        genre=genre,
        limit=limit,
        offset=offset
    )
    
    async def event_generator():
        import time
        import json
        start_time = time.time()
        total = len(movies_data)
        
        # Send initial progress
        yield f"event: progress\ndata: {json.dumps({'status': 'starting', 'progress': 0, 'total': total})}\n\n"
        await asyncio.sleep(0.1)
        
        # Filter movies
        yield f"event: progress\ndata: {json.dumps({'status': 'filtering', 'progress': 50, 'total': total})}\n\n"
        
        filtered = filter_movies(
            movies_data,
            start_year=query.start_year,
            end_year=query.end_year,
            genre=query.genre
        )
        
        total_count = len(filtered)
        
        # Apply pagination
        paginated_movies = filtered[offset:offset + limit]
        
        elapsed = time.time() - start_time
        
        # If it took more than 2 seconds, send progress updates
        if elapsed > 2.0 or total > 10000:
            yield f"event: progress\ndata: {json.dumps({'status': 'complete', 'progress': 100, 'total': total, 'results': total_count})}\n\n"
            await asyncio.sleep(0.1)
        
        # Send results with pagination metadata
        result_data = {
            "count": total_count,
            "limit": limit,
            "offset": offset,
            "has_more": offset + limit < total_count,
            "movies": [m.dict() for m in paginated_movies]
        }
        yield f"event: results\ndata: {json.dumps(result_data)}\n\n"
    
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        }
    )


@router.get("/stats")
async def get_stats():
    """Get statistics about the movie database."""
    if not movies_data:
        return {"count": 0}
    
    years = [m.year for m in movies_data if m.year is not None]
    genres_set = set()
    for movie in movies_data:
        genres_set.update([g.strip() for g in movie.genres.split(',') if g.strip()])
    
    return {
        "total_movies": len(movies_data),
        "year_range": {
            "min": min(years) if years else None,
            "max": max(years) if years else None
        },
        "unique_genres": len(genres_set),
        "genres": sorted(list(genres_set))
    }
