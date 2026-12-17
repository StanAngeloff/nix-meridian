{
  checkout = "/data/projects/github.com/cosuno/cosuno";
  journals = "/data/tmp/cosuno/journals";
  session = "{{story}}+finish";
  prompts = {
    withJournal = "/stans-additions:finish-story {{journal}} #{{number}} has received {{verdict}}";
    withoutJournal = "/stans-additions:finish-story {{repository}}#{{number}} has received {{verdict}}. This work doesn't have a dedicated journal. Look for ongoing work that mentions it.";
  };
  profile = "cosuno";
}
