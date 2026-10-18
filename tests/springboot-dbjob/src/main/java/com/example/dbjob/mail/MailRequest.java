package com.example.dbjob.mail;

import java.io.Serializable;

public record MailRequest(String mailId, String to, String template) implements Serializable {
}
