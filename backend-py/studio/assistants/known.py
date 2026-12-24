"""What the platform knows about its own errors, without a language model."""

from studio.shared.models import ApiModel


class KnownCause(ApiModel):
    code: str
    meaning: str
    advice: list[str]


_CONNECTION = "Test the connection on the Connections page."
_KNOWN: dict[str, tuple[str, list[str]]] = {
    "ValidationFailed": ("The execution did not start, because the workflow, its inputs or the permissions did not "
                         "fit.", ["Read the message: it names what is missing.", "Correct it and start again. Nothing "
                                                                                 "was done."]),
    "InvalidInput": ("An input does not have the expected type or breaks its condition.",
                     ["Correct the input and start again."]),
    "MissingConfiguration": ("A configuration key has no value for this environment.",
                             ["Add the value on the Configuration page."]),
    "ExpressionError": ("An expression could not be computed, often because a value was missing.",
                        ["Look at the variables of the step before.", "Use has(...) to check for values that may be "
                                                                      "missing."]),
    "TypeError": ("A value had another type than the activity expects.", ["Convert it, for example with double(...)."]),
    "ConnectionNotFound": ("There is no enabled connection with this name for the environment.",
                           ["Create or enable it on the Connections page."]),
    "CredentialNotFound": ("There is no credential with this name for the environment.",
                           ["Create it on the Credentials page."]),
    "CredentialUnavailable": ("The worker did not get the credential.",
                              ["Check that the credential and its connection still exist and are enabled.",
                               "Check that the secret store is running."]),
    "HostNotAllowed": ("The credential may not be sent to this host.",
                       ["Check the address. If it is right, add the host to the credential's allowed hosts."]),
    "ConnectionFailed": ("The other system could not be reached, or it refused the sign-in.",
                         [_CONNECTION, "Check the credential, the server name and the worker's network."]),
    "OperationTimeout": ("The other system took longer than the limit.",
                         ["Try again when it is less busy.", "Raise the time limit of the activity."]),
    "Timeout": ("The activity did not finish within its time limit.",
                ["Check that a suitable worker is online.", "Raise the limit, or add a retry."]),
    "RateLimited": ("The other system or a language model limits how often it may be asked.",
                    ["Set a limit of operations per minute on the connection.", "Add a retry with a pause."]),
    "SqlError": ("The database refused the statement. Nothing was changed.",
                 ["Test the statement with the same values in a database tool."]),
    "UnexpectedRowCount": ("Another number of rows than expected would have changed, so nothing was changed.",
                           ["Look at the rows the statement finds. Perhaps the work was done already."]),
    "ApiRequestFailed": ("The API could not be reached or gave an unusable answer.",
                         ["Check the address and whether the service is running."]),
    "HttpStatusError": ("The API answered with a status the activity does not accept.",
                        ["Read the answer in the message.", "Check the credential and the request's content."]),
    "BrowserActionFailed": ("A step on the web page could not be done, often because the page looks different.",
                            ["Look at the screenshot 'failure' in the evidence.", "Correct the selector of the step "
                                                                                  "named in the message."]),
    "DesktopActionFailed": ("A step in the desktop application could not be done.",
                            ["Look at the screenshot 'failure' in the evidence.",
                             "Check that nothing covers the application and that the session is unlocked."]),
    "ExpectationFailed": ("The application did not show what the workflow expected.",
                          ["Look at the screenshot 'failure' in the evidence. The data may be wrong, or the "
                           "application changed."]),
    "ApplicationNotAllowed": ("The worker's owner has not allowed this application.",
                              ["Allow it on the worker with 'studio-worker allow-app'."]),
    "WorkerInfrastructureFailure": ("The worker could not do its work, for example because the browser did not start.",
                                    ["Look at the worker's page and its log.", "Run it again on another worker."]),
    "OutcomeUnknown": ("The contact was lost while something was being changed. Nobody knows whether it took effect.",
                       ["Look in the other system whether the change was made.", "Only then run it again."]),
    "SubWorkflowFailed": ("A workflow called by this one failed.", ["Look at its steps, which are listed below the "
                                                                    "calling step."]),
    "ApprovalTimedOut": ("Nobody decided in time.", ["Ask the approvers, and start it again.",
                                                     "Give the approver role to more members."]),
    "ExecutionTimedOut": ("The workflow's own time limit was reached.",
                          ["Look at which step was waiting.", "Raise the limit in the workflow's settings if the work "
                                                              "really takes longer."]),
    "LoopLimitExceeded": ("A loop ran more often than allowed.", ["Check the condition that should end it."]),
    "DocumentNotFound": ("The activity did not get a usable document.",
                         ["Check that it was uploaded to the automation's workspace.",
                          "Read files with a connector as Base64, not as text."]),
    "DocumentUnreadable": ("The file could not be opened.", ["Open it yourself. It may be damaged or protected with a "
                                                             "password."]),
    "DocumentTypeUnknown": ("The document fits none of the document types clearly.",
                            ["Choose the type in the activity, or add keywords to the document types."]),
    "DocumentNotReliable": ("Values were missing or doubtful, and the activity may not ask a person.",
                            ["Set 'Review by a person' to whenNeeded.", "Improve the document type."]),
    "ScanNotReadable": ("The worker cannot read scans.", ["Install a Windows language with text recognition on the "
                                                          "worker."]),
    "ModelUnavailable": ("The language model did not answer.",
                         [_CONNECTION, "Set a fallback model on the connection."]),
    "ModelRefused": ("The language model declined to answer.", ["Check the task and the data it was given.",
                                                                "Set a fallback model on the connection."]),
    "InvalidModelOutput": ("The language model gave no usable answer.",
                           ["Try again.", "Describe the wanted values more precisely."]),
    "BudgetExceeded": ("The monthly budget of the AI connection is used up.",
                       ["Raise the budget on the Connections page, or wait for the next month."]),
    "AgentLimitExceeded": ("The AI agent found no answer in the allowed number of turns.",
                           ["Make the task smaller or clearer.", "Allow more turns."]),
}


def known_cause(code: str | None) -> KnownCause | None:
    found = _KNOWN.get(code or "")
    return KnownCause(code=code or "", meaning=found[0], advice=found[1]) if found else None
