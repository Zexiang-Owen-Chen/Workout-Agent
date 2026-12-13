from fastapi import FastAPI

app = FastAPI()

@app.get("/")
def home():
    return {"message": "Workout Agent is running"}