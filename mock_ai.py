"""HTTP mock for exercising inter-service integration. Not a trained model."""
from typing import Literal
from fastapi import FastAPI
from pydantic import BaseModel,Field
from core.adapters import MockAI
from core.models import Analysis

app=FastAPI(title='SkyNet synthetic AI adapter',version='0.3.0')
ai=MockAI()
class AnalyzeRequest(BaseModel):
    text:str=Field(max_length=4000)
    context:dict
    mode:Literal['jev','llm']
    allowed_actions:list[str]

@app.get('/health')
def health():return {'status':'ok','adapter':'synthetic_mock','real_model':False}

@app.post('/v1/analyze',response_model=Analysis)
def analyze(body:AnalyzeRequest):return ai.analyze(body.text,body.context,body.mode,body.allowed_actions)
