import uvicorn # VS Code Debugging
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .modules import default, auth, category, entry, quick_entry

app = FastAPI(
    swagger_ui_parameters={"docExpansion": "none"}
)

app.include_router(default.router)
app.include_router(auth.router)
app.include_router(category.router)
app.include_router(entry.router)
app.include_router(quick_entry.router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# VS Code Debugging
if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000, workers=4)