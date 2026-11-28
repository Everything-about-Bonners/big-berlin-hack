# Slide: Architecture Diagram

This slide highlights the 5 partner technologies used in BureauCat: Gemini, Tavily, Vonage, ClickHouse, and Aikido, plus Gradium as a stretch goal/experience partner.

```mermaid
graph LR
    %% Styling
    classDef default fill:#f9f9f9,stroke:#333,stroke-width:2px;
    classDef partner fill:#d4edda,stroke:#28a745,stroke-width:2px;
    classDef stretch fill:#ffeeba,stroke:#fd7e14,stroke-width:2px,stroke-dasharray: 5 5;
    classDef core fill:#cce5ff,stroke:#007bff,stroke-width:2px;
    classDef user fill:#fff3cd,stroke:#ffc107,stroke-width:2px;

    %% Components
    User[User Browser]:::user

    subgraph BureauCat["BureauCat Application"]
        API[FastAPI Layer]:::core
        Agent[Agent Pipeline]:::core
        Forms[Form Engine]:::core
    end

    subgraph Partners["Partner Technologies"]
        Gemini("Gemini<br/>(AI & Checklist)"):::partner
        Tavily("Tavily<br/>(Official Sources)"):::partner
        Vonage("Vonage<br/>(2FA & SMS)"):::partner
        ClickHouse[("ClickHouse<br/>(Cases & Reminders)")]:::partner
        Gradium("Gradium<br/>(Voice In/Out - Stretch)"):::stretch
    end

    subgraph Security["Security & Repo"]
        Repo[Source Code]:::core
        Aikido{"Aikido<br/>(Security Scanner)"}:::partner
    end

    %% Runtime Connections
    User -- HTTP --> API
    API --> Agent
    API --> Forms
    
    API -.-> Vonage
    API -.-> ClickHouse
    API -.-> Gradium
    Agent -.-> Gemini
    Agent -.-> Tavily

    %% Security Connections
    Aikido -. Scans Repo .-> Repo
```
