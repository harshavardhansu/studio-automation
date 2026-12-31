# User guide

For people who start automations, decide, or look at results. Which pages you see depends on your roles.

## Sign in

Open the address your administrator gave you. At the first sign-in you set a password and a second factor (an app on your phone that shows six digits). You are asked again when the page was closed for 30 minutes, and after 10 hours at the latest. An open page stays signed in, so lock your computer when you leave it.

If it says "Your account has not been provisioned", an administrator has to add you.

## Start an automation

1. **Automations**, open one, **Run**.
2. Fill in the inputs. Choose the environment: *Test* to try, *Production* for real work.
3. The execution opens. You can leave the page; the work goes on.

| Status | Meaning |
|---|---|
| Queued, Running | it works, or waits for a worker |
| Waiting for approval | a person has to decide |
| Succeeded | done |
| Failed | not done; the reason is at the top |
| **Unknown** | **it is not clear whether the last step was done. Look in the other system before you run it again** |

**Re-run** does the same again. To correct an input first: **More > Run with other inputs**.

When something failed, the page says the likely cause. **Ask the failure analyst** gives a longer answer, if your administrator has set up an AI model. Further down are the steps, and the screenshots of the workers.

## Decide

**Approvals** lists what waits for you, with a number in the menu.

- **Approval:** read what will happen, then approve or reject. A comment helps those who look at it later.
- **Document to check:** the page on the left, the values on the right. What is doubtful is marked. Correct it, then accept or reject.

Your name and the time are recorded.

## Documents and queues

- **Documents:** upload a file, see its values, compare two files. One that was only added can be processed later (**Process**).
- **Work queues:** a list of things to be done, such as orders. You can add one, see what became of it, and put a failed one in again.

## Questions

The page **AI** answers questions about your automations and drafts workflows, if your administrator has set up a model. An answer is a suggestion. Check it.

## When something goes wrong

Give your administrator the address of the page and, if there is one, the reference in the message.
