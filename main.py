from fastapi import FastAPI
from app.movies import router as movies_router, load_movies_from_csv, movies_data, movies_file_path

app = FastAPI(
    title="Movie API",
    version="1.0.0",
)

app.include_router(movies_router)


@app.on_event("startup")
async def startup_event():
    """Load movies from CSV file on startup."""
    if movies_file_path.exists():
        loaded_movies = load_movies_from_csv(movies_file_path)
        movies_data.clear()
        movies_data.extend(loaded_movies)
        print(f"Loaded {len(movies_data)} movies from {movies_file_path}")
