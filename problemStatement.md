# Problem Statement

## AI-Powered Restaurant Recommendation System (Zomato Use Case)

### Context

Food discovery platforms such as Zomato hold large catalogs of restaurants, but users still have to scan listings and compare location, cuisine, cost, and ratings by hand. Structured filters can narrow the list, yet they do not explain why one restaurant is a better fit than another, and they struggle with softer preferences such as “family-friendly” or “quick service.”

This project builds an AI-powered restaurant recommendation service inspired by Zomato. The system combines a real restaurant dataset with a Large Language Model (LLM) so that recommendations are both grounded in data and written in a clear, personalized way.

### Objective

Design and implement an application that:

- Takes user preferences such as location, budget, cuisine, and ratings
- Uses a real-world dataset of restaurants
- Leverages an LLM to generate personalized, human-like recommendations
- Displays clear and useful results to the user

### System Workflow

The application follows five stages, from raw data to a ranked list the user can act on.

#### 1. Data Ingestion

- Load and preprocess the Zomato dataset from Hugging Face: [ManikaSaini/zomato-restaurant-recommendation](https://huggingface.co/datasets/ManikaSaini/zomato-restaurant-recommendation)
- Extract relevant fields such as restaurant name, location, cuisine, cost, and rating

#### 2. User Input

Collect user preferences:

| Preference | Examples |
| --- | --- |
| Location | Delhi, Bangalore |
| Budget | Low, medium, high |
| Cuisine | Italian, Chinese |
| Minimum rating | A numeric threshold the user sets |
| Additional preferences | Family-friendly, quick service |

#### 3. Integration Layer

- Filter and prepare relevant restaurant data based on user input
- Pass the structured results into an LLM prompt
- Design a prompt that helps the LLM reason about the options and rank them

#### 4. Recommendation Engine

Use the LLM to:

- Rank restaurants
- Provide explanations of why each recommendation fits the user’s preferences
- Optionally summarize the choices

#### 5. Output Display

Present the top recommendations in a user-friendly format. Each result should include:

- Restaurant name
- Cuisine
- Rating
- Estimated cost
- An AI-generated explanation

### Expected Outcome

A working recommendation service that filters real Zomato restaurant data against the user’s constraints, then uses an LLM to rank the remaining options and explain each suggestion in plain language.
