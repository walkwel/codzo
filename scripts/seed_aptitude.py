"""Seed the aptitude & reasoning bank with ready-to-use demo questions.

For local testing and rehearsals only — these are generic, publicly known
practice questions, not confidential assessment content. Safe to re-run: any
question whose exact prompt already exists in the bank is skipped.

Usage:
    python scripts/seed_aptitude.py
    python scripts/seed_aptitude.py --base-url http://127.0.0.1:8078 --username admin

Credentials default to CODZO_ADMIN_USERNAME / CODZO_ADMIN_PASSWORD from the
environment (matches what the running API was started with).
"""
from __future__ import annotations

import argparse
import os
import sys

import httpx

# category, difficulty, prompt, options[4], correct_index, explanation, marks, tags
QUESTIONS: list[dict] = [
    # ---------------------------------------------------------------- quantitative aptitude
    dict(category="Quantitative aptitude", difficulty="Easy", prompt="What is 15% of 240?",
         options=["32", "34", "36", "38"], correct_index=2,
         explanation="15% of 240 = 0.15 × 240 = 36.", marks=1, tags=["percentages"]),
    dict(category="Quantitative aptitude", difficulty="Medium",
         prompt="A train **150 m** long crosses a pole in 15 seconds. What is its speed in km/h?",
         options=["30", "36", "40", "45"], correct_index=1,
         explanation="Speed = 150 m / 15 s = 10 m/s = 10 × 18/5 = 36 km/h.", marks=2, tags=["speed-distance-time", "trains"]),
    dict(category="Quantitative aptitude", difficulty="Easy",
         prompt="A shirt costs ₹540 after a 10% discount on its marked price. What was the marked price?",
         options=["₹580", "₹600", "₹610", "₹590"], correct_index=1,
         explanation="Marked price × 0.9 = 540, so marked price = 540 / 0.9 = ₹600.", marks=1, tags=["discount", "percentages"]),
    dict(category="Quantitative aptitude", difficulty="Medium",
         prompt="The average of five consecutive even numbers is 50. What is the largest number?",
         options=["52", "54", "56", "58"], correct_index=1,
         explanation="The average of consecutive numbers equals the middle term, so the numbers are 46, 48, 50, 52, 54; the largest is 54.",
         marks=2, tags=["averages"]),
    dict(category="Quantitative aptitude", difficulty="Medium",
         prompt="A sum of ₹12,000 is invested at 10% simple interest per annum. What is the interest after 3 years?",
         options=["₹3,200", "₹3,600", "₹3,800", "₹4,000"], correct_index=1,
         explanation="SI = P × R × T / 100 = 12000 × 10 × 3 / 100 = ₹3,600.", marks=2, tags=["simple-interest"]),
    dict(category="Quantitative aptitude", difficulty="Hard",
         prompt="Pipes A and B can fill a tank in 20 and 30 minutes respectively. If both are opened together, in how many minutes will the tank be full?",
         options=["10", "12", "14", "15"], correct_index=1,
         explanation="Combined rate = 1/20 + 1/30 = 5/60 = 1/12, so the tank fills in 12 minutes.", marks=3, tags=["pipes-and-cisterns"]),
    dict(category="Quantitative aptitude", difficulty="Easy",
         prompt="What is the simple interest on ₹5,000 at 8% per annum for 2 years?",
         options=["₹700", "₹750", "₹800", "₹850"], correct_index=2,
         explanation="SI = 5000 × 8 × 2 / 100 = ₹800.", marks=1, tags=["simple-interest"]),
    dict(category="Quantitative aptitude", difficulty="Medium",
         prompt="The ratio of boys to girls in a class is 3:2. If there are 18 boys, how many girls are there?",
         options=["10", "12", "14", "16"], correct_index=1,
         explanation="18 boys correspond to 3 parts, so 1 part = 6; girls = 2 parts = 12.", marks=2, tags=["ratios"]),
    # ---------------------------------------------------------------- logical reasoning
    dict(category="Logical reasoning", difficulty="Easy",
         prompt="Find the next number in the series: 2, 6, 12, 20, 30, ?",
         options=["36", "40", "42", "44"], correct_index=2,
         explanation="Each term is n(n+1): 1×2, 2×3, 3×4, 4×5, 5×6, 6×7 = 42.", marks=1, tags=["number-series"]),
    dict(category="Logical reasoning", difficulty="Easy", prompt="Find the odd one out.",
         options=["Apple", "Banana", "Carrot", "Mango"], correct_index=2,
         explanation="Carrot is a vegetable; the rest are fruits.", marks=1, tags=["classification"]),
    dict(category="Logical reasoning", difficulty="Medium",
         prompt="If MONDAY is coded as NPOEBZ, how is FRIDAY coded using the same rule?",
         options=["GSJEBZ", "FSJEBZ", "GSJEBY", "GRJEBZ"], correct_index=0,
         explanation="Each letter shifts forward by one: M→N, O→P, N→O, D→E, A→B, Y→Z. Applying the same shift to FRIDAY gives GSJEBZ.",
         marks=2, tags=["coding-decoding"]),
    dict(category="Logical reasoning", difficulty="Medium",
         prompt="All roses are flowers. Some flowers fade quickly. Which conclusion follows?",
         options=["All roses fade quickly", "Some roses fade quickly", "No rose fades quickly", "None of the above"],
         correct_index=3, explanation="The premises don't establish any certain relationship between roses and fading, so no conclusion follows.",
         marks=2, tags=["syllogisms"]),
    dict(category="Logical reasoning", difficulty="Easy",
         prompt="Which figure completes the pattern: Square, Triangle, Circle, Square, Triangle, ?",
         options=["Square", "Triangle", "Circle", "Hexagon"], correct_index=2,
         explanation="The sequence repeats every three terms, so the next shape is Circle.", marks=1, tags=["pattern-completion"]),
    dict(category="Logical reasoning", difficulty="Medium",
         prompt="A is the brother of B. B is the sister of C. C is the father of D. How is A related to D?",
         options=["Uncle", "Father", "Grandfather", "Cousin"], correct_index=0,
         explanation="A and C are siblings (both siblings of B), and C is D's father, so A is D's uncle.", marks=2, tags=["blood-relations"]),
    dict(category="Logical reasoning", difficulty="Hard",
         prompt="In a row of children, Rahul is 7th from the left and 12th from the right. How many children are in the row?",
         options=["18", "19", "20", "17"], correct_index=0,
         explanation="Total = (position from left) + (position from right) − 1 = 7 + 12 − 1 = 18.", marks=3, tags=["seating-arrangement"]),
    dict(category="Logical reasoning", difficulty="Medium", prompt="Find the next term: AZ, BY, CX, DW, ?",
         options=["EV", "FV", "EU", "DV"], correct_index=0,
         explanation="The first letter advances (A, B, C, D, E…) while the second letter retreats (Z, Y, X, W, V…).",
         marks=2, tags=["letter-series"]),
    # ---------------------------------------------------------------- verbal ability
    dict(category="Verbal ability", difficulty="Easy", prompt="Choose the word most similar in meaning to **candid**.",
         options=["Frank", "Secretive", "Careless", "Proud"], correct_index=0,
         explanation="Candid means open and honest, closest to frank.", marks=1, tags=["synonyms"]),
    dict(category="Verbal ability", difficulty="Easy", prompt="Choose the word opposite in meaning to **abundant**.",
         options=["Plentiful", "Scarce", "Huge", "Excess"], correct_index=1,
         explanation="Abundant means plentiful; its opposite is scarce.", marks=1, tags=["antonyms"]),
    dict(category="Verbal ability", difficulty="Medium", prompt="Fill in the blank: She has been working here ____ 2019.",
         options=["since", "for", "from", "at"], correct_index=0,
         explanation="\"Since\" is used with a specific point in time; \"for\" would be used with a duration.", marks=2, tags=["grammar"]),
    dict(category="Verbal ability", difficulty="Easy", prompt="Choose the correctly spelt word.",
         options=["Accomodate", "Acommodate", "Accommodate", "Acomodate"], correct_index=2,
         explanation="The correct spelling is \"accommodate\" — double c, double m.", marks=1, tags=["spelling"]),
    dict(category="Verbal ability", difficulty="Medium", prompt="Choose the word most similar in meaning to **meticulous**.",
         options=["Careless", "Thorough", "Hasty", "Vague"], correct_index=1,
         explanation="Meticulous means showing great attention to detail; thorough is the closest synonym.", marks=2, tags=["synonyms"]),
    dict(category="Verbal ability", difficulty="Medium", prompt="Identify the correctly punctuated sentence.",
         options=["Its a great day, isnt it", "It's a great day, isn't it?", "Its' a great day isn't it", "It is a great day, isnt' it?"],
         correct_index=1, explanation="\"It's\" (it is) and \"isn't\" need apostrophes, and the sentence is a question.",
         marks=2, tags=["punctuation"]),
    dict(category="Verbal ability", difficulty="Easy", prompt="Choose the word opposite in meaning to **generous**.",
         options=["Kind", "Stingy", "Wealthy", "Honest"], correct_index=1,
         explanation="The opposite of generous (giving freely) is stingy.", marks=1, tags=["antonyms"]),
    dict(category="Verbal ability", difficulty="Hard",
         prompt="Choose the option that best replaces the underlined idiom: He decided to **bite the bullet** and accept the layoff.",
         options=["give up", "face the difficulty bravely", "celebrate", "delay the decision"], correct_index=1,
         explanation="\"Bite the bullet\" means to face a difficult or unpleasant situation with courage.", marks=3, tags=["idioms"]),
    # ---------------------------------------------------------------- data interpretation
    dict(category="Data interpretation", difficulty="Medium",
         prompt=("The table shows the marks obtained by four students in two subjects.\n\n"
                 "| Student | Maths | Science |\n|---|---|---|\n| A | 72 | 68 |\n| B | 85 | 79 |\n| C | 60 | 74 |\n| D | 90 | 82 |\n\n"
                 "Which student scored the highest total marks?"),
         options=["A", "B", "C", "D"], correct_index=3,
         explanation="Totals: A=140, B=164, C=134, D=172. D has the highest total.", marks=2, tags=["tables"]),
    dict(category="Data interpretation", difficulty="Easy",
         prompt="A company's quarterly sales (in ₹ lakh) are: Q1 = 40, Q2 = 55, Q3 = 35, Q4 = 70. What is the average quarterly sales?",
         options=["₹45 lakh", "₹48 lakh", "₹50 lakh", "₹52 lakh"], correct_index=2,
         explanation="Average = (40 + 55 + 35 + 70) / 4 = 200 / 4 = ₹50 lakh.", marks=1, tags=["averages"]),
    dict(category="Data interpretation", difficulty="Medium",
         prompt=("A pie chart shows the share of 600 students across four streams: Science 40%, Commerce 30%, "
                 "Arts 20%, Vocational 10%. How many students chose Commerce?"),
         options=["120", "150", "180", "200"], correct_index=2,
         explanation="30% of 600 = 180 students.", marks=2, tags=["pie-chart"]),
    dict(category="Data interpretation", difficulty="Medium",
         prompt="Revenue grew from ₹2,00,000 in 2023 to ₹2,50,000 in 2024. What is the percentage growth?",
         options=["20%", "25%", "30%", "15%"], correct_index=1,
         explanation="Growth % = (250000 − 200000) / 200000 × 100 = 25%.", marks=2, tags=["percentages", "trends"]),
    dict(category="Data interpretation", difficulty="Easy",
         prompt="In a survey of 500 people, 300 prefer tea and 150 prefer coffee; the rest prefer neither. What percentage prefer neither?",
         options=["50%", "10%", "20%", "30%"], correct_index=1,
         explanation="Neither = 500 − 300 − 150 = 50 people; 50 / 500 × 100 = 10%.", marks=1, tags=["percentages"]),
    dict(category="Data interpretation", difficulty="Medium",
         prompt="A bar chart shows runs scored by a batsman in five matches: 45, 60, 30, 75, 90. What is the median score?",
         options=["45", "60", "75", "30"], correct_index=1,
         explanation="Sorted: 30, 45, 60, 75, 90 — the middle value is 60.", marks=2, tags=["bar-chart", "statistics"]),
    # ---------------------------------------------------------------- technical & general aptitude
    dict(category="Technical aptitude", difficulty="Medium",
         prompt="Which data structure uses Last-In-First-Out (LIFO) ordering?",
         options=["Queue", "Stack", "Linked list", "Graph"], correct_index=1,
         explanation="A stack pushes and pops from the same end, giving LIFO ordering.", marks=2, tags=["data-structures"]),
    dict(category="Technical aptitude", difficulty="Easy", prompt="What is the time complexity of binary search on a sorted array of size n?",
         options=["O(n)", "O(n log n)", "O(log n)", "O(1)"], correct_index=2,
         explanation="Binary search halves the search space each step, giving O(log n).", marks=1, tags=["algorithms", "complexity"]),
    dict(category="General", difficulty="Easy", prompt="Which of these is **not** one of the primary colours of light (RGB)?",
         options=["Red", "Green", "Yellow", "Blue"], correct_index=2,
         explanation="The primary colours of light are Red, Green and Blue; yellow is a secondary colour.", marks=1, tags=["general-knowledge"]),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default=os.environ.get("CODZO_SEED_BASE_URL", "http://127.0.0.1:8078"))
    parser.add_argument("--username", default=os.environ.get("CODZO_ADMIN_USERNAME", "admin"))
    parser.add_argument("--password", default=os.environ.get("CODZO_ADMIN_PASSWORD"))
    args = parser.parse_args()
    if not args.password:
        print("Set --password or CODZO_ADMIN_PASSWORD.", file=sys.stderr)
        return 2

    with httpx.Client(base_url=args.base_url, timeout=20.0) as client:
        login = client.post("/api/platform/admin/login", json={"username": args.username, "password": args.password})
        if login.status_code != 200:
            print(f"Login failed ({login.status_code}): {login.text}", file=sys.stderr)
            return 1
        existing = {q["prompt"] for q in client.get("/api/platform/admin/aptitude/questions", params={"archived": False}).json()}

        created, skipped, failed = 0, 0, 0
        for question in QUESTIONS:
            if question["prompt"] in existing:
                skipped += 1
                continue
            response = client.post("/api/platform/admin/aptitude/questions", json=question)
            if response.status_code >= 400:
                failed += 1
                print(f"FAILED ({response.status_code}): {question['prompt'][:60]!r}: {response.text}")
                continue
            created += 1

        counts = client.get("/api/platform/admin/aptitude/categories").json()
        print(f"Created {created}, skipped {skipped} already present, {failed} failed.")
        print("Bank by category: " + ", ".join(f"{c['name']} ({c['count']})" for c in counts if c["count"]))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
