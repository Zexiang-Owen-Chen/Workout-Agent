from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import database
from resources import resolve_resource

app = FastAPI()

database.init_db()

@app.get("/")
def home():
    return {"Message" : "Working Agent is running."}

@app.get("/users/{user_id}")
def get_user(user_id : int):
    user = database.get_user(user_id)

    if user is None:
        raise HTTPException(
            status_code=404,
            detail="User not found"
        )

    return user

@app.get("/workouts")
def get_wortouts (user_id : int, exercise : str):
    return {"user_id": user_id, "exercise": exercise}

class User (BaseModel):
    name : str
    age : int
    height : float
    weight : float
    baseline_body_condition:str
    goal:str

@app.post("/users")
def create_user(user: User):
    user_id = database.create_user(
        user.name,
        user.age,
        user.height,
        user.weight,
        user.baseline_body_condition,
        user.goal
    )
    return {"user_id" : user_id}

class WeightUpdate (BaseModel):
    weight: float

@app.patch("/users/{user_id}/weight")
def update_weight (user_id : int, data : WeightUpdate):
    affected_row = database.update_weight(user_id, data.weight)

    if affected_row == 0:
        raise HTTPException(
            status_code=404,
            detail="User not found"
        )

    return {"user_id":user_id, "weight": data.weight}

@app.delete("/users/{user_id}")
def delete_user (user_id:int):
    affected_row = database.delete_user(user_id)

    if affected_row == 0:
        raise HTTPException(
            status_code=404,
            detail="User not found"
        )

    return {"Message": "User deleted successfully"}

@app.get("/api/{resource}/{record_id}")
def get_record(resource: str, record_id: int):
    try:
        table = resolve_resource(resource)
    except ValueError as error:
        raise HTTPException(
            status_code=404,
            detail=str(error)
        )

    return {
        "table": table,
        "record_id": record_id
    }