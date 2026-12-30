import json
from unittest import TestCase

from description_cleanup import clean_description
from personalized_agent import listing_data, scoring_prompt


class DescriptionCleanupTests(TestCase):
    def test_scoring_only(self):
        description = ("Build APIs. Check out our Tech Blog . "
                       "Privacy Example will process your personal information in accordance "
                       "with our&nbsp; Candidate Privacy Policy . Example is an equal opportunity employer. "
                       "Remote in India. Visa sponsorship available.")
        job = {"title": "Engineer", "description": description}
        cleaned = json.loads(scoring_prompt("", job))
        self.assertEqual(cleaned["description"], "Build APIs. Remote in India. Visa sponsorship available.")
        self.assertEqual(job["description"], description)
        self.assertEqual(listing_data(job)["description"], description)

    def test_keep_mixed_and_relevant_content(self):
        text = ("Follow us on LinkedIn for remote roles. "
                "We do not discriminate based on background but require security clearance. "
                "Experience with privacy policy compliance. Salary $100,000. "
                "5 years of C++ and Node.js. No visa sponsorship. "
                "Our company builds clinical AI products. Apply before Friday.")
        self.assertEqual(clean_description(text), text)

    def test_deduplicate_and_fallback(self):
        line = "You will own a team of engineers building payments infrastructure."
        self.assertEqual(clean_description(line + " " + line), line)
        for text in (None, "", "We are an equal opportunity employer."):
            self.assertEqual(clean_description(text), text)
