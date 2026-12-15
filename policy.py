from fractions import Fraction

STAGES = {
    1: ["Introduction to AI for Beginners", "ChatGPT Mastery for Beginners", "AI Tools for Productivity", "AI Tools for Students", "AI Tools for Office Work"],
    2: ["How to Use AI to Earn Online", "Prompt Engineering Fundamentals", "AI-Powered Content Creation"],
    3: ["AI Workflow Automation", "LLM Applications & API Integration", "Prompt Optimization & Context Engineering", "AI Copilot Design for Business Use Cases", "No-Code / Low-Code AI App Development"],
    4: ["RAG Systems", "AI Agents & Autonomous Workflows", "Multi-step AI Orchestration", "AI System Design & Architecture", "Model Evaluation & Optimization"],
    5: ["MLOps & Deployment", "Fine-tuning & Custom AI Models", "Enterprise AI Governance & Responsible AI", "AI Product Strategy & ROI Design", "AI-led Transformation Frameworks"],
}
TITLES = {
    1:"Certificate in AI Foundations & Literacy",
    2:"Certificate in Applied AI & Prompt Engineering",
    3:"Certificate in AI Workflow Automation & Integration",
    4:"Certificate in Advanced AI Systems & Architecture",
    5:"Certificate in Enterprise AI Strategy & Transformation",
    6:"Master Certificate in AI Transformation & Enterprise Architecture",
}
DURATIONS = {1:45,2:60,3:90,4:120,5:120,6:180}
MASTER = dict(zip(("concepts","application","problem_solving","architecture","strategy","capstone"),(10,15,20,20,15,20)))
DIMENSIONS = ("accuracy","reasoning","feasibility","risk","relevance","completeness")
DEFAULT = {stage: {"minutes":minutes,"attempts":3,"wait_hours":48,"master_weights":MASTER if stage==6 else {},
                   "difficulty":{"foundational":2,"intermediate":5,"advanced":8,"expert":5} if stage==6 else {},
                   "draw":20 if stage==6 else 12}
           for stage,minutes in DURATIONS.items()}
POLICY_REVISION = "1.0"

def decide(stage, layers, critical_pass, completed, weights=None):
    scores={k:Fraction(v) for k,v in layers.items()}
    if stage==6:
        weights=weights or MASTER
        if set(scores)!=set(MASTER) or set(weights)!=set(MASTER) or sum(weights.values())!=100:
            raise ValueError("Master requires six weighted layers")
        total=sum(scores[k]*weights[k] for k in MASTER)/100
        required=critical_pass and min(scores.values())>=70 and scores["capstone"]>=80
    else:
        total=scores["stage"]
        required=True
    if not all(0<=v<=100 for v in scores.values()):
        raise ValueError("Scores must be 0–100")
    passed=completed and total>=85 and required
    result="competency" if passed else "participation" if completed else "incomplete"
    band=("Exceptional" if total>=95 else "Advanced Proficiency" if total>=90 else
          "Certified Proficient" if total>=85 else "Developing Proficiency" if total>=70 else
          "Further Development Required")
    return {"exact":str(total),"display":f"{float(total):.2f}", "result":result,
            "band":band if passed or total<85 else "Mandatory conditions not met",
            "critical_pass":critical_pass,"layers":{k:str(v) for k,v in scores.items()}}
