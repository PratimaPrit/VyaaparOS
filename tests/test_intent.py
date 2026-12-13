import unittest
from datetime import date, timedelta

from server.intent import interpret

TODAY = date(2026, 12, 12)  # a Saturday
TOMORROW = TODAY + timedelta(days=1)

# text -> expected fields.
CASES = [
    ("Order 50 rice packets by tomorrow", dict(purchase=True, reminders=False, sku="rice-1kg", quantity=50, deadline=TOMORROW)),
    ("buy 20 packets tomorrow", dict(purchase=True, reminders=False, sku=None, quantity=20, deadline=TOMORROW)),
    ("kal tak 20 packet mangwao", dict(purchase=True, reminders=False, sku=None, quantity=20, deadline=TOMORROW)),
    ("5 packet namak kal tak chahiye", dict(purchase=True, reminders=False, sku=None, quantity=5, deadline=TOMORROW)),
    ("payment collect karo", dict(purchase=False, reminders=True)),
    ("उधार वालों को मैसेज भेजो", dict(purchase=False, reminders=True)),
    ("follow up on pending payments", dict(purchase=False, reminders=True)),
    ("telephone bill", dict(purchase=False, reminders=False)),
    ("what is my order status", dict(purchase=False, reminders=False)),
    ("Remind Rajesh Patel about his overdue payment", dict(purchase=False, reminders=True, sku=None)),
    ("Tell me a joke", dict(purchase=False, reminders=False)),
    ("What is the price of a medal?", dict(purchase=False, reminders=False, sku=None)),
    # Weights are not pack counts.
    ("order 15 kg rice by tomorrow", dict(purchase=True, sku=None, quantity=None, deadline=TOMORROW)),
    ("order 5 kg rice by tomorrow", dict(purchase=True, sku="rice-5kg", quantity=None)),
    ("मुझे 10 किलो दाल कल के लिए चाहिए", dict(purchase=True, sku="dal-1kg", quantity=None, deadline=TOMORROW)),
    ("2 bag 5 kg chawal", dict(sku="rice-5kg", quantity=2)),
    ("10 litre tel", dict(sku="oil-1l", quantity=None)),
    # Two items go to clarification instead of dropping one.
    ("10 packet dal aur 20 packet chawal kal tak", dict(purchase=True, sku=None, quantity=None, deadline=TOMORROW)),
    # Dates: parso before kal; weekdays are the next occurrence after today.
    ("parso tak 10 packet chawal", dict(deadline=TODAY + timedelta(days=2))),
    ("day after tomorrow order 10 rice packets", dict(deadline=TODAY + timedelta(days=2))),
    ("परसों तक 10 पैकेट चावल", dict(deadline=TODAY + timedelta(days=2))),
    ("order 10 rice packets by next Monday", dict(deadline=date(2026, 12, 14))),
    ("Saturday tak 10 packet chawal", dict(deadline=date(2026, 12, 19))),
    ("somvar tak 10 packet chawal", dict(deadline=date(2026, 12, 14))),
    ("आज 10 पैकेट चावल", dict(deadline=TODAY)),
]


class Interpret(unittest.TestCase):
    def test_cases(self):
        for text, expected in CASES:
            intent = interpret(text, TODAY)
            with self.subTest(text=text):
                self.assertEqual(
                    {k: getattr(intent, k) for k in expected}, expected
                )


if __name__ == "__main__":
    unittest.main()
