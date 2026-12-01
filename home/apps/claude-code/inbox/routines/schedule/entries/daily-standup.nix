# Prepares the daily standup an hour ahead, so the sheet is ready and there is time to act on what it flags.
{
  name = "Daily standup";
  triggers.schedule = {
    at = "Mon..Fri 10:00";
    # The standup is at 11:00. From then on the skill prepares the next day's standup instead.
    maximum-drift = "50min";
  };
  prompt = "/stans-additions:prepare-standup -- write the finished sheet to {{output}}";
  output = "/data/tmp/cosuno/standups/{{run}}.md";
  session = {
    cwd = "/data/projects/github.com/cosuno/cosuno";
    profile = "cosuno";
  };
}
