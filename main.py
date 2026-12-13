from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()

@app.get("/")
def home():
    return {"Message" : "Working Agent is running."}

@app.get("/users/{user_id}")
def get_user(user_id : int):
    return {"user_id" : user_id}

@app.get("/workouts")
def get_wortouts (user_id : int, exercise : str):
    return {"user_id": user_id, "exercise": exercise}

class User (BaseModel):
    name : str
    age : int
    height : float
    weight : float

@app.post("/users")
def create_user(user: User):
    return user
    