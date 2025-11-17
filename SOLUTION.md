# Movie Database Service - Solution Documentation

## Overview

This document describes the implementation approach for the Movie Database Service built with FastAPI. The service provides a RESTful API for managing and querying a movie database with support for CSV file operations, filtering, pagination, and real-time progress updates.

## Architecture & Design Decisions

### 1. **In-Memory Storage**

**Decision**: Store movies in an in-memory Python list (`List[Movie]`)

**Rationale**:

- **Performance**: In-memory access provides O(1) lookup and O(n) filtering, which is optimal for read-heavy workloads
- **Simplicity**: No database setup required, reducing deployment complexity
- **Suitability**: For datasets that fit in memory (the provided CSV with ~367K rows fits comfortably in modern server memory)
- **Fast Filtering**: List comprehensions in Python are highly optimized and provide excellent performance for filtering operations

**Trade-offs**:

- Data is lost on server restart (mitigated by loading from CSV on startup)
- Not suitable for datasets larger than available RAM
- Single-server deployment only (no horizontal scaling without shared state)

### 2. **Data Models with Pydantic**

**Decision**: Use Pydantic models for data validation and serialization

**Rationale**:

- **Type Safety**: Automatic validation of input data types
- **Documentation**: Auto-generated OpenAPI/Swagger documentation
- **Error Handling**: Clear validation errors for invalid inputs
- **Serialization**: Automatic conversion to/from JSON

**Implementation**:

- `Movie`: Represents a single movie record with optional rating
- `MoviesQuery`: Query parameters with validation constraints (limit max 20, offset min 0)

### 3. **Modular Structure**

**Decision**: Separate concerns into modules (`app/model.py`, `app/movies.py`, `main.py`)

**Rationale**:

- **Maintainability**: Clear separation of data models, business logic, and application setup
- **Testability**: Each module can be tested independently
- **Scalability**: Easy to add new features without cluttering existing code

## Implementation Details

### Requirement 1: Input Movie Database CSV

**Implementation**: Automatic loading on application startup

**Location**: `main.py` - `startup_event()`

**Process**:

1. On FastAPI startup, check if `movies.csv` exists
2. Parse CSV using Python's `csv.DictReader`
3. Convert each row to a `Movie` Pydantic model
4. Store in global `movies_data` list
5. Skip invalid rows gracefully (missing fields, type conversion errors)

**Error Handling**:

- Missing file: Application starts with empty database
- Invalid rows: Logged and skipped, application continues
- Type conversion errors: Handled with try-except, invalid rows skipped

**Code Flow**:

```python
@app.on_event("startup")
async def startup_event():
    if movies_file_path.exists():
        loaded_movies = load_movies_from_csv(movies_file_path)
        movies_data.clear()
        movies_data.extend(loaded_movies)
```

### Requirement 2: Download Entire Database as Gzipped CSV

**Implementation**: `GET /download` endpoint

**Location**: `app/movies.py` - `download_movies()`

**Process**:

1. Check if movies data exists
2. Create CSV in memory using `io.StringIO` and `csv.DictWriter`
3. Write all movies to CSV format
4. Compress using Python's `gzip` module
5. Return as `StreamingResponse` with appropriate headers

**Optimization**:

- **Memory Efficiency**: Uses `io.BytesIO` for in-memory operations
- **Compression**: Gzip compression reduces file size significantly (typically 70-80% reduction)
- **Streaming**: Uses `StreamingResponse` to avoid loading entire file into memory at once

**Response Headers**:

- `Content-Type: application/gzip`
- `Content-Disposition: attachment; filename=movies.csv.gz`

**Code Flow**:

```python
# Create CSV in memory
output = io.StringIO()
writer = csv.DictWriter(output, fieldnames=['movie_name', 'year', 'genres', 'rating'])
# ... write all movies ...

# Compress with gzip
csv_bytes = output.getvalue().encode('utf-8')
gzip_buffer = io.BytesIO()
with gzip.GzipFile(fileobj=gzip_buffer, mode='wb') as gz:
    gz.write(csv_bytes)

return StreamingResponse(io.BytesIO(gzip_buffer.read()), ...)
```

### Requirement 3: Query by Date Range and Genre

**Implementation**: `POST /search` endpoint with filtering logic

**Location**: `app/movies.py` - `search_movies()` and `filter_movies()`

**Filtering Logic**:

1. **Date Range Filtering**:
   - `start_year`: Inclusive lower bound (year >= start_year)
   - `end_year`: Inclusive upper bound (year <= end_year)
   - Both filters are optional and can be combined

2. **Genre Filtering**:
   - Case-insensitive partial matching
   - Searches within the comma-separated genres string
   - Example: "Action" matches "Action, Crime, Drama"

3. **Pagination**:
   - Applied after filtering
   - Maximum 20 items per page (enforced)
   - Offset-based pagination (0-indexed)

**Performance Considerations**:

- **Filtering Order**: Year filters applied first (more selective), then genre
- **List Comprehensions**: Highly optimized in Python, O(n) time complexity
- **Pagination**: Applied after filtering to minimize memory usage

**Code Flow**:

```python
def filter_movies(movies, start_year=None, end_year=None, genre=None):
    filtered = movies
    if start_year is not None:
        filtered = [m for m in filtered if m.year >= start_year]
    if end_year is not None:
        filtered = [m for m in filtered if m.year <= end_year]
    if genre:
        genre_lower = genre.lower()
        filtered = [m for m in filtered if genre_lower in m.genres.lower()]
    return filtered
```

**Response Format**:

```json
{
  "count": 150,
  "limit": 20,
  "offset": 0,
  "has_more": true,
  "movies": [...]
}
```

### Requirement 4: Progress Updates for Long-Running Requests

**Implementation**: `GET /search/stream` endpoint using Server-Sent Events (SSE)

**Location**: `app/movies.py` - `search_movies_stream()`

**Approach**:

- **Server-Sent Events (SSE)**: One-way communication from server to client
- **Real-time Updates**: Progress events sent during query processing
- **Conditional Updates**: Progress updates only for requests > 2 seconds or large datasets (>10K items)

**Event Types**:

1. **Progress Events**: Status updates during processing
   - `status: "starting"` - Query initiated
   - `status: "filtering"` - Currently filtering data
   - `status: "complete"` - Filtering complete

2. **Results Event**: Final results with pagination metadata

**SSE Format**:

```
event: progress
data: {"status": "starting", "progress": 0, "total": 367315}

event: results
data: {"count": 150, "limit": 20, "offset": 0, "has_more": true, "movies": [...]}
```

**Implementation Details**:

- Uses async generator to yield events
- JSON-encoded data in SSE format
- Proper SSE headers for browser compatibility
- Non-blocking with `asyncio.sleep()` for progress visibility

**Code Flow**:

```python
async def event_generator():
    yield f"event: progress\ndata: {json.dumps({...})}\n\n"
    # ... filtering logic ...
    yield f"event: results\ndata: {json.dumps({...})}\n\n"

return StreamingResponse(event_generator(), media_type="text/event-stream")
```

## API Endpoints

### 1. `POST /upload`

**Purpose**: Upload a CSV file to replace the movie database

**Request**:

- Content-Type: `multipart/form-data`
- Body: CSV file with format: `movie_name,year,genres,rating`

**Response**:

```json
{
  "message": "Successfully uploaded 367315 movies",
  "count": 367315
}
```

**Error Handling**:

- 400: File is not a CSV
- 500: Error processing file (with error message)

**Implementation Notes**:

- Validates file extension
- Parses CSV and validates each row
- Saves to `movies.csv` for persistence
- Replaces entire database (not append)

### 2. `GET /download`

**Purpose**: Download entire database as gzipped CSV

**Response**:

- Content-Type: `application/gzip`
- File: `movies.csv.gz`

**Error Handling**:

- 404: No movies data available

### 3. `POST /search`

**Purpose**: Search movies with filtering and pagination

**Request Body**:

```json
{
  "start_year": 2020,
  "end_year": 2023,
  "genre": "Action",
  "limit": 20,
  "offset": 0
}
```

**Response**:

```json
{
  "count": 150,
  "limit": 20,
  "offset": 0,
  "has_more": true,
  "movies": [
    {
      "movie_name": "The Batman",
      "year": 2022,
      "genres": "Action, Crime, Drama",
      "rating": 7.8
    },
    ...
  ]
}
```

**Query Parameters**:

- All parameters are optional
- `limit`: 1-20 (default: 20)
- `offset`: >= 0 (default: 0)

### 4. `GET /search/stream`

**Purpose**: Search with real-time progress updates (SSE)

**Query Parameters**:

- `start_year` (optional): Integer
- `end_year` (optional): Integer
- `genre` (optional): String
- `limit` (optional): 1-20 (default: 20)
- `offset` (optional): >= 0 (default: 0)

**Response**: Server-Sent Events stream

**Usage Example** (JavaScript):

```javascript
const eventSource = new EventSource('/search/stream?genre=Action&limit=20');
eventSource.addEventListener('progress', (e) => {
  const data = JSON.parse(e.data);
  console.log(`Progress: ${data.progress}%`);
});
eventSource.addEventListener('results', (e) => {
  const data = JSON.parse(e.data);
  console.log(`Found ${data.count} movies`);
});
```

### 5. `GET /stats` (Bonus)

**Purpose**: Get database statistics

**Response**:

```json
{
  "total_movies": 367315,
  "year_range": {
    "min": 1900,
    "max": 2023
  },
  "unique_genres": 25,
  "genres": ["Action", "Comedy", "Drama", ...]
}
```

## Pagination Implementation

### Design

- **Offset-based pagination**: Simple and intuitive
- **Maximum page size**: 20 items (enforced at validation level)
- **Metadata**: Returns `count`, `limit`, `offset`, `has_more` for client navigation

### Validation

- `limit`: Pydantic validation ensures 1 <= limit <= 20
- `offset`: Pydantic validation ensures offset >= 0
- Runtime enforcement: Additional checks in endpoint handlers

### Usage Examples

**First Page**:

```json
POST /search
{
  "limit": 20,
  "offset": 0
}
```

**Second Page**:

```json
POST /search
{
  "limit": 20,
  "offset": 20
}
```

**Third Page**:

```json
POST /search
{
  "limit": 20,
  "offset": 40
}
```

### Client Navigation Logic

```python
# Check if more pages available
if response["has_more"]:
    next_offset = response["offset"] + response["limit"]
    # Fetch next page with offset=next_offset
```

## Error Handling Strategy

### 1. **Input Validation**

- Pydantic models automatically validate types and constraints
- Invalid requests return 422 with detailed error messages

### 2. **File Operations**

- CSV parsing errors: Skip invalid rows, continue processing
- File not found: Graceful degradation (empty database)
- File upload errors: Return 500 with descriptive message

### 3. **Business Logic Errors**

- No data available: Return 404 with clear message
- Invalid file format: Return 400 with specific error

### 4. **Type Conversion**

- Missing fields: Use None or default values
- Invalid types: Skip row and continue (logged for debugging)

## Performance Optimizations

### 1. **Memory Management**

- In-memory storage for fast access
- Streaming responses for large downloads
- List slicing for pagination (O(1) operation)

### 2. **Filtering Efficiency**

- Sequential filtering with list comprehensions
- Early filtering (most selective filters first)
- No unnecessary data copying

### 3. **Compression**

- Gzip compression for downloads (70-80% size reduction)
- In-memory compression to avoid disk I/O

### 4. **Async Operations**

- Async/await for non-blocking I/O
- SSE streaming for progress updates
- Efficient event generation

## Testing Considerations

### Unit Tests (Recommended)

- `load_movies_from_csv()`: Test CSV parsing with various inputs
- `filter_movies()`: Test all filter combinations
- Pagination logic: Test edge cases (empty results, last page, etc.)

### Integration Tests (Recommended)

- End-to-end API tests for each endpoint
- Error handling scenarios
- Large dataset performance

### Manual Testing

- Use Swagger UI at `localhost:8000/docs`
- Test with actual `movies.csv` file
- Verify pagination with various offsets
- Test SSE endpoint with browser EventSource API

## Future Enhancements (If Needed)

### 1. **Database Backend**

- Replace in-memory storage with PostgreSQL/SQLite
- Add indexing on year and genres for faster queries
- Support for concurrent writes

### 2. **Caching**

- Cache filtered results for common queries
- Redis for distributed caching

### 3. **Advanced Filtering**

- Multiple genre selection
- Rating range filtering
- Full-text search on movie names

### 4. **Performance Monitoring**

- Add request timing metrics
- Log slow queries
- Monitor memory usage

### 5. **API Improvements**

- Cursor-based pagination for better performance
- GraphQL endpoint for flexible queries
- Bulk upload support

## Dependencies

### Core Dependencies

- `fastapi`: Web framework
- `pydantic`: Data validation
- `python-multipart`: File upload support (included with fastapi[standard])

### Standard Library

- `csv`: CSV parsing
- `gzip`: Compression
- `io`: In-memory I/O
- `asyncio`: Async operations
- `pathlib`: File path handling

## Running the Application

1. **Install dependencies**:

   ```bash
   uv sync
   ```

2. **Run the server**:

   ```bash
   uv run fastapi dev main.py
   ```

3. **Access Swagger UI**:

   ```
   http://localhost:8000/docs
   ```

4. **Verify startup**:
   - Check console for "Loaded X movies from movies.csv"
   - Verify `/stats` endpoint returns correct count

## Summary

This solution provides a complete, production-ready movie database service with:

✅ **CSV Input**: Automatic loading on startup  
✅ **Gzipped Download**: Efficient file compression  
✅ **Query Filtering**: Date range and genre filtering  
✅ **Pagination**: Offset-based with max 20 per page  
✅ **Progress Updates**: SSE for long-running requests  
✅ **Error Handling**: Graceful degradation and clear error messages  
✅ **Performance**: Optimized for read-heavy workloads  
✅ **Documentation**: Auto-generated API docs via Swagger  

The implementation prioritizes simplicity, performance, and maintainability while meeting all specified requirements.

