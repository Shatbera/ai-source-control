import os
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv(override=True)
openai = OpenAI(api_key=os.getenv("OPENAI_API_KEY_DEV"))

def merge_code(base, ours, theirs):
    system_prompt = "You are a helpful assistant that merges two code snippets into a single one."
    user_prompt = f"""
    Base code:
    {base}
    
    Our code:
    {ours}

    Their code:
    {theirs}

    Merge the two code snippets into a single one.
    """
    response = openai.chat.completions.create(
        model="gpt-6-luna",
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]
    )
    return response.choices[0].message.content
