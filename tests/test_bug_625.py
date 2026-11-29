from datetime import date
from unittest.mock import patch

from app import agent
from app.models import AskRequest, Situation


def test_move_in_date_year_correction():
    # Today is 2026-11-29
    today = date(2026, 11, 29)
    req = AskRequest(message="I moved from Bonn to Berlin on 20 November. How do I register?")
    
    # Let's mock gemini.understand to return what it would now return
    # actually we want to test the guard logic.
    with patch("app.integrations.gemini.understand") as mock_under, \
         patch("app.agent.classify") as mock_class, \
         patch("app.agent.guess_city") as mock_guess, \
         patch("app.agent._search_pool"), \
         patch("app.agent.search_plan", return_value=[]), \
         patch("app.agent.get_city_documents", return_value=[]), \
         patch("app.agent.city_domains", return_value=[]), \
         patch("app.agent.tavily"), \
         patch("app.agent.postcheck"), \
         patch("app.agent.live_config"), \
         patch("app.agent.store"), \
         patch("app.agent.clickhouse"), \
         patch("app.agent.forms"), \
         patch("app.agent.safety"), \
         patch("app.agent.case_types"):
        
        # Test 1: Gemini returns a date far in the past (e.g., 2023-11-20) because no year was in message
        mock_under.return_value = Situation(service="anmeldung", move_in_date="2023-11-20")
        mock_class.return_value = "anmeldung"
        mock_guess.return_value = "Berlin"
        
        def mock_step(name, msg): pass
        def mock_rem(): return 5.0

        # Run agent logic up to clean_queries
        try:
            agent._ask_live(req, today, mock_step, mock_step, False, mock_rem, False, 0.0)
        except Exception:
            pass # we just want to see situation.move_in_date after understand
            
        assert mock_under.return_value.move_in_date is None

        # Test 2: Gemini returns a date close to today (e.g., 2026-11-20)
        mock_under.return_value = Situation(service="anmeldung", move_in_date="2026-11-20")
        try:
            agent._ask_live(req, today, mock_step, mock_step, False, mock_rem, False, 0.0)
        except Exception:
            pass
            
        assert mock_under.return_value.move_in_date == "2026-11-20"
        
        # Test 3: Gemini returns a date far in the past but the message HAS the year
        req_with_year = AskRequest(message="I moved from Bonn to Berlin on 20 November 2023. How do I register?")
        mock_under.return_value = Situation(service="anmeldung", move_in_date="2023-11-20")
        try:
            agent._ask_live(req_with_year, today, mock_step, mock_step, False, mock_rem, False, 0.0)
        except Exception:
            pass
            
        assert mock_under.return_value.move_in_date == "2023-11-20"

